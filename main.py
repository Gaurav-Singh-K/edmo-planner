import json, math, os, re, threading, uuid
from datetime import datetime, timezone
import psycopg
from psycopg.types.json import Jsonb
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from generators import get_generator

# Demo identities only. Replace with real authentication before any deployment.
USERS = {"demo-marketing": {"name": "Maya", "role": "marketing"},
         "demo-advisor": {"name": "Arun", "role": "advisor"}}
# channel: (label, cost per registration USD, share of budget, audience note, reason)
CHANNELS = {
 "meta": ("Meta ads", 40, .30, "Interest and lookalike audiences", "Broad reach for awareness"),
 "linkedin": ("LinkedIn ads", 85, .25, "Job title and seniority targeting", "Reaches working professionals"),
 "google": ("Google Search", 55, .25, "People searching for this program", "Captures existing intent"),
 "retargeting": ("Retargeting", 30, .10, "Past site visitors", "Warm visitors convert cheaply"),
 "email": ("Email", 12, .07, "Opted-in inquiries", "Low-cost nurture of known leads"),
 "organic": ("Organic social", 25, .03, "Current followers", "Low-cost social proof")}
LIMITS = {"google": {"headline": 30, "description": 90}, "meta": {"headline": 40, "body": 125},
          "retargeting": {"headline": 40, "body": 125}, "linkedin": {"headline": 70, "body": 150},
          "email": {"subject": 60}, "organic": {"body": 280}}
PROMISE = re.compile(r"guarantee|assured (admission|placement|job)|100% (admission|acceptance|placement)|"
    r"instant admission|get (admitted|accepted|hired)|secure your (admission|job)|"
    r"you(['’]ll| will) (be |get )?(admitted|accepted|hired|promoted|earn|land)|double your salary", re.I)

def check(asset):
    c, errors = asset["content"], []
    if asset["kind"] == "form":
        ok = any(f.get("name") == "email_consent" and f.get("type") == "checkbox"
                 and "email" in str(f.get("label", "")).lower() for f in c.get("fields", []))
        if not ok: errors.append("Form needs an email_consent checkbox whose label mentions email.")
        texts = [str(f.get("label", "")) for f in c.get("fields", [])]
    else:
        texts = list(c.values())
        for key, val in c.items():
            for prefix, n in LIMITS.get(asset["channel"], {}).items():
                if key.startswith(prefix) and len(val) > n:
                    errors.append(f"{key} is {len(val)} characters; the limit is {n}.")
    if any(PROMISE.search(t) for t in texts):
        errors.append("Text promises admission or an outcome.")
    return errors

LOCK = threading.Lock()
READY = set()
SCHEMA = [
    "create table if not exists campaigns(seq bigserial, id text primary key, data jsonb not null)",
    "create table if not exists audit(seq bigserial primary key, created_at text, username text, action text)"]

def db():
    """Use as `with db() as con`: commits (or rolls back) and closes on exit."""
    url = os.getenv("DATABASE_URL")
    if not url: raise RuntimeError("Set DATABASE_URL, e.g. postgresql://user:password@localhost:5432/edmo")
    key = (url, os.getenv("PGOPTIONS"))
    if key not in READY:
        with psycopg.connect(url) as con:
            for statement in SCHEMA: con.execute(statement)
        READY.add(key)
    return psycopg.connect(url)

def save(c, user, action):
    """State change and audit entry commit together."""
    with db() as con:
        con.execute("insert into campaigns(id, data) values(%s, %s) on conflict (id) do update set data = excluded.data",
                    (c["id"], Jsonb(c)))
        con.execute("insert into audit(created_at, username, action) values(%s, %s, %s)",
                    (datetime.now(timezone.utc).isoformat(timespec="seconds"), user["name"], f"{action} [{c['id']}]"))

def load(cid):
    with db() as con:
        row = con.execute("select data from campaigns where id=%s", (cid,)).fetchone()
    if not row: raise HTTPException(404, "Campaign not found")
    return row[0]

def marketing(x_token: str = Header("")):
    user = USERS.get(x_token)
    if not user: raise HTTPException(401, "Sign in first")
    if user["role"] != "marketing": raise HTTPException(403, "The planner is for Marketing users only")
    return user

class Brief(BaseModel):
    event_type: str = Field(min_length=1, max_length=40)
    program: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=100)
    starts_at: datetime
    audience: str = Field(min_length=1, max_length=200)
    goal: int = Field(gt=0)
    budget: float = Field(gt=0, allow_inf_nan=False)

class Plan(BaseModel):
    budgets: dict[str, float]  # selected channel -> budget

class Edit(BaseModel):
    content: dict

class Confirm(BaseModel):
    confirm: bool = False

app = FastAPI(title="EDMO 360 planner")

def editable(cid):
    c = load(cid)
    if c["status"] == "launched": raise HTTPException(409, "Already launched")
    return c

def asset_of(c, aid):
    for a in c["assets"]:
        if a["id"] == aid: return a
    raise HTTPException(404, "Asset not found")

def make(kind, channel, brief, variant=0):
    if kind == "form":
        content = {"fields": [
            {"name": "full_name", "label": "Full name", "type": "text", "required": True},
            {"name": "email", "label": "Email", "type": "email", "required": True},
            {"name": "email_consent", "label": "I agree to receive email from Connected University",
             "type": "checkbox", "required": False}]}
    else:
        content = get_generator().generate(kind, channel, brief, variant)
    a = {"id": channel if kind == "ad" else kind, "kind": kind, "channel": channel,
         "content": content, "variant": variant, "approved": False}
    a["errors"] = check(a)
    return a

@app.get("/")
def index(): return FileResponse(os.path.join(os.path.dirname(__file__), "static/index.html"))

@app.get("/api/me")
def me(u=Depends(marketing)): return u

@app.get("/api/campaigns")
def listing(u=Depends(marketing)):
    with db() as con:
        return [r[0] for r in con.execute("select data from campaigns order by seq desc")]

@app.get("/api/audit")
def audit(u=Depends(marketing)):
    with db() as con:
        rows = con.execute("select created_at, username, action from audit order by seq desc limit 100").fetchall()
    return [dict(zip(("at", "user", "action"), r)) for r in rows]

@app.post("/api/campaigns")
def create(b: Brief, u=Depends(marketing)):
    brief = b.model_dump(mode="json")
    options = [{"channel": k, "label": v[0], "cpr": v[1], "budget": math.floor(b.budget * v[2]),
                "audience": f"{v[3]}: {b.audience}", "reason": v[4]} for k, v in CHANNELS.items()]
    c = {"id": uuid.uuid4().hex[:8], "brief": brief, "options": options, "status": "recommended", "assets": []}
    with LOCK: save(c, u, "created brief")
    return c

@app.post("/api/campaigns/{cid}/plan")
def approve_plan(cid: str, p: Plan, u=Depends(marketing)):
    with LOCK:
        c = editable(cid)
        if not p.budgets or any(k not in CHANNELS or not math.isfinite(v) or v <= 0 for k, v in p.budgets.items()):
            raise HTTPException(422, "Select at least one channel, each with a budget above 0")
        if sum(p.budgets.values()) > c["brief"]["budget"]:
            raise HTTPException(422, "Selected budgets exceed the paid budget")
        for o in c["options"]:
            o["budget"] = p.budgets.get(o["channel"], o["budget"])
        c["selected"], c["status"], c["assets"] = list(p.budgets), "plan_approved", []
        save(c, u, f"approved plan {p.budgets}")
    return c

@app.post("/api/campaigns/{cid}/drafts")
def drafts(cid: str, u=Depends(marketing)):
    with LOCK:
        c = editable(cid)
        if c["status"] != "plan_approved": raise HTTPException(409, "Approve a plan first (drafts are created once)")
        c["assets"] = [make("ad", ch, c["brief"]) for ch in c["selected"]]
        c["assets"] += [make("landing", "landing", c["brief"]), make("form", "form", c["brief"])]
        c["status"] = "drafts"
        save(c, u, "generated drafts")
    return c

@app.put("/api/campaigns/{cid}/assets/{aid}")
def edit(cid: str, aid: str, e: Edit, u=Depends(marketing)):
    with LOCK:
        c = editable(cid); a = asset_of(c, aid)
        if a["kind"] == "form":
            f = e.content.get("fields")
            valid = set(e.content) == {"fields"} and isinstance(f, list) and all(isinstance(x, dict) for x in f)
        else:
            valid = set(e.content) == set(a["content"]) and all(isinstance(v, str) and v.strip() for v in e.content.values())
        if not valid: raise HTTPException(422, "Keep the same fields, with no empty values")
        a.update(content=e.content, approved=False); a["errors"] = check(a)
        save(c, u, f"edited {aid}")
    return c

@app.post("/api/campaigns/{cid}/assets/{aid}/{action}")
def act(cid: str, aid: str, action: str, u=Depends(marketing)):
    with LOCK:
        c = editable(cid); a = asset_of(c, aid)
        if action == "approve":
            errors = check(a)
            if errors: raise HTTPException(422, " ".join(errors))
            a["approved"] = True
        elif action == "regenerate":
            a.update(make(a["kind"], a["channel"], c["brief"], a["variant"] + 1))
        else: raise HTTPException(404, "Unknown action")
        save(c, u, f"{action} {aid}")
    return c

@app.post("/api/campaigns/{cid}/launch")
def launch(cid: str, body: Confirm, u=Depends(marketing)):
    with LOCK:
        c = editable(cid)
        if not c["assets"] or any(not a["approved"] or check(a) for a in c["assets"]):
            raise HTTPException(409, "Every asset must be approved before launch")
        if not body.confirm: raise HTTPException(400, "Confirmation required")
        c["status"] = "launched"
        c["live"] = [f"{CHANNELS[k][0]} campaign (simulated)" for k in c["selected"]] + ["Landing page (simulated)", "Registration form (simulated)"]
        save(c, u, "launched")
    return c

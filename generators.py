"""One text-generation interface, two implementations."""
import json, os, urllib.request

def fit(text, n):
    if len(text) <= n: return text
    return text[:n + 1].rsplit(" ", 1)[0][:n].rstrip(" ,:-")

class TemplateGenerator:
    """Offline. variant rotates the wording on regenerate."""
    def generate(self, kind, channel, b, variant=0):
        p, e, a = b["program"], b["event_type"], b["audience"]
        day = b["starts_at"][:10]
        hook = ["Join our", "Save your seat:", "Come to the"][variant % 3]
        cta = ["Register free", "Save your seat", "Reserve a spot"][variant % 3]
        body = f"{hook} {p} {e} on {day}. Meet faculty and ask your questions."
        if kind == "landing":
            return {"headline": b["title"], "subhead": f"A {e} about the {p} at Connected University",
                    "body": f"{body} Designed for {a}.", "cta": cta}
        if channel == "google":
            return {"headline1": fit(f"{p} {e}", 30), "headline2": fit("Connected University", 30),
                    "headline3": cta, "description1": fit(body, 90),
                    "description2": fit(f"{cta} for {day}. Learn about curriculum and fees.", 90)}
        if channel == "email":
            return {"subject": fit(f"{cta}: {p} {e}", 60), "body": f"Hello,\n\n{body}\n\n{cta}."}
        if channel == "organic":
            return {"body": fit(f"{body} {cta}.", 280)}
        return {"headline": fit(f"{p} {e}", 40), "body": fit(f"{body} {cta}.", 125)}

class LLMGenerator:
    """Optional. Falls back to the template on any failure; output still goes through checks."""
    def __init__(self, key):
        self.key, self.fallback = key, TemplateGenerator()

    def generate(self, kind, channel, b, variant=0):
        base = self.fallback.generate(kind, channel, b, variant)
        prompt = (f"Write {kind} copy for {channel} for this event at Connected University: {json.dumps(b)}. "
                  f"Return only JSON with the same keys and similar or shorter lengths as {json.dumps(base)}. "
                  f"Never promise admission or outcomes. Variation {variant}.")
        req = urllib.request.Request("https://api.anthropic.com/v1/messages",
            data=json.dumps({"model": os.getenv("LLM_MODEL", "claude-haiku-5-5"), "max_tokens": 800,
                             "messages": [{"role": "user", "content": prompt}]}).encode(),
            headers={"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                text = "".join(c.get("text", "") for c in json.load(r)["content"])
            out = json.loads(text[text.index("{"):text.rindex("}") + 1])
            if set(out) == set(base) and all(isinstance(v, str) for v in out.values()):
                return out
        except Exception as ex:
            print("LLM failed, using template:", type(ex).__name__)
        return base

def get_generator():
    key = os.getenv("ANTHROPIC_API_KEY")
    return LLMGenerator(key) if key else TemplateGenerator()

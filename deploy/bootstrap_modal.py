"""One-time cloud provisioning. The app password is sealed to the operator's public key."""
import base64
import json
import os
import pathlib
import re
import secrets
import subprocess
import tempfile
import time
import urllib.request
import http.cookiejar

ORIGIN = "https://m1kay0--video2context-cloud-web.modal.run"

def budget_payload(env):
    names = ("V2C_DAILY_MICRO", "V2C_MONTHLY_MICRO", "V2C_MICRO_PER_SECOND")
    payload = {}
    for name in names:
        value = env.get(name, "")
        if not re.fullmatch(r"[0-9]{1,12}", value) or int(value) == 0:
            raise ValueError(f"{name} must be a positive integer of at most 12 digits.")
        payload[name] = value
    return payload


def main():
    try:
        budget = budget_payload(os.environ)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    a, b = os.environ.get("MODAL_TOKEN_ID", ""), os.environ.get("MODAL_TOKEN_SECRET", "")
    a, b = a.strip(), b.strip()
    # Accept dashboard formatting, including a copied CLI setup command.
    combined = a + " " + b
    id_match = re.search(r"\bak-[A-Za-z0-9_-]+", combined)
    secret_match = re.search(r"\bas-[A-Za-z0-9_-]+", combined)
    if id_match and secret_match:
        a, b = id_match.group(), secret_match.group()
    if a.startswith("as-") and b.startswith("ak-"):
        a, b = b, a
    if not a or not b:
        raise SystemExit("Missing Modal deployment credentials.")
    os.environ.update(MODAL_TOKEN_ID=a, MODAL_TOKEN_SECRET=b)
    password = secrets.token_urlsafe(32)
    print("::add-mask::" + password, flush=True)
    with tempfile.TemporaryDirectory() as temp:
        config = pathlib.Path(temp) / "secret.json"
        config.write_text(json.dumps({"V2C_PASSWORD":password,"V2C_SESSION_SECRET":secrets.token_urlsafe(48),"V2C_PUBLIC_ORIGIN":ORIGIN,**budget}))
        # Bootstrap-only: a repeat of this initial deployment rotates the password.
        subprocess.run(["modal","secret","create","--force","v2c-web","--from-json",str(config)],check=True)
    sealed = subprocess.run(["openssl","pkeyutl","-encrypt","-pubin","-inkey","deploy/bootstrap-public.pem","-pkeyopt","rsa_padding_mode:oaep","-pkeyopt","rsa_oaep_md:sha256"],input=password.encode(),stdout=subprocess.PIPE,check=True).stdout
    print("V2C_SEALED_PASSWORD="+base64.b64encode(sealed).decode(),flush=True)
    subprocess.run(["modal","deploy","modal_app.py"],check=True)
    # Verify the actually deployed endpoint and private session with no secrets in logs.
    opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def request(path, data=None, headers=None):
        h={"Origin":ORIGIN,"X-V2C":"1",**(headers or {})}
        if isinstance(data,dict):
            data=json.dumps(data).encode()
            h["Content-Type"]="application/json"
        with opener.open(urllib.request.Request(ORIGIN+path,data=data,headers=h),timeout=120) as r:
            return json.loads(r.read())
    session=request("/api/session")
    if session.get("authenticated") or not session.get("backend_connected"):
        raise RuntimeError("Unexpected session state")
    assert request("/api/login",{"password":password})["ok"]
    assert request("/api/session")["authenticated"]
    print("V2C_SMOKE: authenticated cloud session verified",flush=True)
    srt=b"1\n00:00:00,000 --> 00:00:02,000\nCloud smoke test. https://github.com/example/demo\n"
    upload=request("/api/uploads",srt,{"X-Filename":"cloud-smoke.srt","Content-Type":"application/octet-stream"})
    job=request("/api/jobs",{"upload":upload["id"],"mode":"speech","model":"tiny","language":"en","ocr_lang":"en","request_id":"modal-initial-smoke"})
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        state=request("/api/jobs/"+job["id"])
        if state["state"]=="completed":
            print("V2C_SMOKE: remote SRT processing completed",flush=True)
            return
        if state["state"] in {"failed","cancelled"}:
            raise RuntimeError("Remote SRT smoke test failed: "+str(state.get("error",""))[:300])
        time.sleep(5)
    raise RuntimeError("Remote SRT smoke test timed out")

if __name__=="__main__":
    main()

"""One authorized live-media smoke test, without exporting credentials or transcript."""
import http.cookiejar
import json
import os
import time
import urllib.request
import modal

app=modal.App("video2context-video-smoke")
@app.function(image=modal.Image.debian_slim(python_version="3.12"),
              cpu=0.25,memory=256,timeout=420,max_containers=1,
              secrets=[modal.Secret.from_name("v2c-web")])
def smoke():
    origin=os.environ["V2C_PUBLIC_ORIGIN"]
    opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def req(path,data=None):
        headers={"X-V2C":"1","Origin":origin}
        if data is not None:
            data=json.dumps(data).encode()
            headers["Content-Type"]="application/json"
        with opener.open(urllib.request.Request(origin+path,data=data,headers=headers),timeout=120) as r:
            return json.loads(r.read())
    assert req("/api/login",{"password":os.environ["V2C_PASSWORD"]})["ok"]
    t=time.monotonic()
    job=req("/api/jobs",{"url":"https://www.youtube.com/watch?v=cug_WU4urew",
        "mode":"balanced","model":"tiny","language":"auto","ocr_lang":"ru",
        "request_id":"modal-live-media-smoke-20261226"})
    jid=job["id"]
    print("V2C_VIDEO_JOB:",jid,flush=True)
    last=None
    while time.monotonic()-t<240:
        row=req("/api/jobs/"+jid)
        stat=(row.get("state"),row.get("stage"))
        if stat!=last:
            print("V2C_VIDEO_STAGE:",json.dumps(stat,ensure_ascii=False),flush=True)
            last=stat
        if row.get("state") in {"completed","failed","cancelled"}:
            m=row.get("metrics") or {}
            return {"state":row.get("state"),"has_media":row.get("has_media",False),
                "frames_saved":m.get("frames_saved",0),"warnings":row.get("warnings",[]),
                "error":row.get("error",""),"seconds":round(time.monotonic()-t,1),"result_id":jid}
        time.sleep(8)
    req("/api/jobs/"+jid+"/cancel",{})
    return {"state":"test_timeout_cancel_requested","seconds":round(time.monotonic()-t,1),"result_id":jid}

@app.local_entrypoint()
def main():
    report=smoke.remote()
    print("V2C_VIDEO_REPORT:",json.dumps(report,ensure_ascii=False))

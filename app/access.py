"""Local research workstation by default. Optional authenticated HTTPS access for an internal pilot."""
import base64
import binascii
import ipaddress
import os
import secrets

from starlette.responses import JSONResponse


READ_POSTS = {"/api/ask", "/api/sql", "/api/bi/preview", "/api/bi/ai-recommend",
              "/api/bi/indicators/preview", "/api/platform-assistant/chat"}


def loopback(host):
    if host=="localhost": return True
    try: return ipaddress.ip_address(host or "").is_loopback
    except ValueError: return False


async def research_access(request, call_next):
    host=request.url.hostname or ""
    peer=request.client.host if request.client else ""
    shared=os.environ.get("DRC_ACCESS_MODE","local").lower()
    if request.method not in {"GET","HEAD","OPTIONS"}:
        origin=request.headers.get("origin")
        if origin and origin!=str(request.base_url).rstrip("/"):
            return JSONResponse({"detail":"请从研究平台同一站点发起操作。"},403)
        if request.headers.get("sec-fetch-site")=="cross-site":
            return JSONResponse({"detail":"此操作仅接受平台同站请求。"},403)
    if shared=="local":
        # TestClient's synthetic peer exists only in in-process tests, while actual sockets supply IPs.
        if not ((loopback(peer) and loopback(host)) or (peer=="testclient" and host=="testserver")):
            return JSONResponse({"detail":"本机模式仅允许从本机地址访问。"},403)
    elif shared=="demo":
        # Cloud demo: visitors use the deployed service without individual credentials.
        allowed=(os.environ.get("RENDER_EXTERNAL_HOSTNAME") or os.environ.get("DRC_ALLOWED_HOSTS", "")).lower().strip()
        if request.method in {"GET", "HEAD"} and request.url.path=="/api/health":
            return await call_next(request)
        if not allowed or host.lower() not in {h.strip() for h in allowed.split(",")} or request.url.scheme!="https":
            return JSONResponse({"detail":"请通过配置的 HTTPS 演示网址访问。"},403)
        request.state.research_user="云端演示访客"
        if request.method not in {"GET","HEAD","OPTIONS"} and request.url.path=="/api/llm/config":
            return JSONResponse({"detail":"云端演示统一使用部署方配置的模型，访客无需填写或修改密钥。"},403)
    elif shared=="internal":
        hosts={h.strip().lower() for h in os.environ.get("DRC_ALLOWED_HOSTS","").split(",") if h.strip()}
        if host.lower() not in hosts or request.url.scheme!="https":
            return JSONResponse({"detail":"内部部署需要已配置的 HTTPS 域名。"},403)
        username=os.environ.get("DRC_EDITOR_USER","")
        password=os.environ.get("DRC_EDITOR_PASSWORD","")
        if not username or not password: return JSONResponse({"detail":"内部访问账号尚未配置。"},503)
        auth=request.headers.get("authorization",""); entered=b""
        if auth[:6].lower()=="basic ":
            try: entered=base64.b64decode(auth[6:],validate=True)
            except (ValueError,binascii.Error): pass
        vu=os.environ.get("DRC_VIEWER_USER",""); vp=os.environ.get("DRC_VIEWER_PASSWORD","")
        editor=secrets.compare_digest(entered,(username+":"+password).encode())
        viewer=bool(vu and vp) and secrets.compare_digest(entered,(vu+":"+vp).encode())
        if not editor and not viewer:
            return JSONResponse({"detail":"需要登录研究平台。"},401,headers={"WWW-Authenticate":'Basic realm="Research", charset="UTF-8"'})
        request.state.research_user=username if editor else vu
        if not editor and request.method not in {"GET","HEAD","OPTIONS"} and request.url.path not in READ_POSTS:
            return JSONResponse({"detail":"该操作需要编辑权限。"},403)
    else:
        return JSONResponse({"detail":"访问模式配置无效。"},503)
    return await call_next(request)

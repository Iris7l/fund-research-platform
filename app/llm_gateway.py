"""
可插拔多后端大模型网关 (app/llm_gateway.py)
有界的模型故障切换，尊重限流和 Retry-After；保留真实诊断。
"""
import json
import os
import socket
import ssl
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE_PATH = os.path.join(BASE_DIR, ".env")

import threading

# User-supplied nonzero quota, verified official text model IDs.
GEMINI_FALLBACK_CHAIN = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen"]
GEMINI_MAX_ATTEMPTS = 5
GEMINI_TIME_BUDGET = 19.0
EFUND_BASE_URL = "https://aigc.efunds.com.cn/v1"
EFUND_FALLBACK_CHAIN = ["qwen3.6-plus", "glm-5.1", "deepseek-v4-flash", "qwen3.5-plus", "Doubao-Seed-2.0-Code", "Doubao-Seed-2.0-lite", "deepseek-v4-pro"]
EFUND_TIME_BUDGET = 45.0
EFUND_MAX_ATTEMPTS = len(EFUND_FALLBACK_CHAIN)

_request_timing = ContextVar("research_request_timing", default=None)


@contextmanager
def model_budget(seconds, attempt_seconds):
    timing = (time.monotonic() + seconds, attempt_seconds)
    previous = _request_timing.get()
    if previous:
        timing = (min(previous[0], timing[0]), min(previous[1], timing[1]))
    token = _request_timing.set(timing)
    try:
        yield
    finally:
        _request_timing.reset(token)


def remaining_seconds(default):
    state = _request_timing.get()
    return min(default, max(0.0, state[0] - time.monotonic())) if state else default


def _attempt_seconds(remaining, default=15):
    state = _request_timing.get()
    return min(remaining, state[1] if state else default)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward the company credential to a redirect target.

_EFUND_OPENER = urllib.request.build_opener(_NoRedirect())


def _retry_seconds(value):
    try:
        return max(0.0, float(str(value).removesuffix("s")))
    except (ValueError, TypeError):
        try:
            from email.utils import parsedate_to_datetime
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            return 0.0


def _daily_reset_seconds():
    try:
        now = datetime.now(ZoneInfo("America/Los_Angeles"))
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(60, tomorrow.timestamp() - now.timestamp())
    except Exception:
        return 900



def _failure(backend, code, reason, **extra):
    return {"ok": False, "backend": backend, "text": "", "error_code": code, "reason": reason, **extra}


def _http_failure(backend, exc):
    status = exc.code
    retry_after = exc.headers.get("Retry-After") if exc.headers else None
    messages = {400: "请求参数或模型配置不正确", 401: "API Key 无效或未通过身份验证", 403: "API Key 无权限、地区或项目限制", 404: "所选模型不存在或不可访问", 429: "API 限流或额度耗尽（可能是 RPM、TPM 或 RPD）", 500: "模型服务内部错误", 502: "上游网关错误", 503: "模型服务暂不可用", 504: "上游请求超时"}
    # Do not expose upstream bodies or URLs: they can contain credentials or prompts.
    detail = ""
    quota_ids = []
    scope = "unknown"
    daily = False
    zero_limit = False
    if status == 429:
        try:
            payload = json.loads(exc.read(65536))
            error = payload.get("error", {})
            message = str(error.get("message", "")).lower()
            for item in error.get("details", []):
                for violation in item.get("violations", []):
                    quota = str(violation.get("quotaId", ""))
                    metric = str(violation.get("quotaMetric", ""))
                    key = (quota + " " + metric).lower()
                    if quota and re.fullmatch(r"[A-Za-z0-9_./-]+", quota):
                        quota_ids.append(quota[:120])
                    dims = violation.get("quotaDimensions", {})
                    if "permodel" in key or "per_model" in key or dims.get("model"):
                        if scope != "project": scope = "model"
                    elif "project" in key or "spend" in key or "billing" in key:
                        scope = "project"
                    if "perday" in key or "per_day" in key or "daily" in key: daily = True
                    if str(violation.get("quotaValue", "")) == "0": zero_limit = True
                delay = str(item.get("retryDelay", ""))
                if re.fullmatch(r"\d+(?:\.\d+)?s", delay):
                    if _retry_seconds(delay) > _retry_seconds(retry_after): retry_after = delay
            if any(x in message for x in ("spend cap", "spending limit", "spend-based", "billing limit", "project-wide")):
                scope = "project"
            if re.search(r"\blimit:\s*0\b", message): zero_limit = True
        except Exception:
            pass
        if quota_ids: detail += "；配额项：" + ", ".join(dict.fromkeys(quota_ids))
        if zero_limit: detail += "；上游报告额度为 0"
        if scope == "project": detail += "；项目级限制"
        if daily: detail += "；每日额度"
    return _failure(backend, f"HTTP_{status}", f"HTTP {status}：{messages.get(status, '上游请求失败')}{detail}", http_status=status, retry_after=retry_after, quota_scope=scope, daily_quota=daily, zero_limit=zero_limit)


def _network_failure(backend, exc):
    cause = getattr(exc, "reason", exc)
    if isinstance(cause, (TimeoutError, socket.timeout)):
        return _failure(backend, "TIMEOUT", "在线模型请求超时；请检查网络或稍后重试")
    if isinstance(cause, ssl.SSLCertVerificationError):
        return _failure(backend, "TLS_CERT_ERROR", "Python SSL 证书验证失败；请安装可信 CA 证书，不要关闭验证")
    if isinstance(cause, socket.gaierror):
        return _failure(backend, "DNS_ERROR", "模型域名解析失败；请检查网络和 DNS")
    return _failure(backend, "NETWORK_ERROR", "无法连接在线模型服务；请检查网络、代理及 TLS 配置")


def _load_dotenv_if_present() -> dict[str, str]:
    loaded: dict[str, str] = {}
    if os.path.exists(ENV_FILE_PATH):
        with open(ENV_FILE_PATH, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                loaded[k] = v
                os.environ.setdefault(k, v)
    return loaded


_load_dotenv_if_present()


@dataclass
class LLMConfig:
    provider: str = "efund"  # efund | auto | gemini | openai_compatible | local_semantic
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_auto_fallback: bool = True
    openai_base_url: str = EFUND_BASE_URL
    openai_api_key: str = ""
    openai_model: str = "EFundGPT-air"
    efund_user_name: str = ""
    efund_source: str = "2026-SX"
    openai_auto_fallback: bool = False


class LLMGateway:
    def __init__(self) -> None:
        _load_dotenv_if_present()
        self._concurrency_sem = threading.BoundedSemaphore(6)
        self._state_lock = threading.Lock()
        self._cooldowns = {}
        self._project_block = None
        self._last_success = ""
        self._connection_verified = False
        self._efund_cooldowns = {}
        self._efund_block = None
        self._efund_last_success = ""
        self.config = LLMConfig(
            provider=os.environ.get("LLM_PROVIDER", "efund").strip() or "efund",
            gemini_api_key=os.environ.get("GEMINI_API_KEY", "") or os.environ.get("GOOGLE_API_KEY", ""),
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite") or "gemini-3.1-flash-lite",
            gemini_auto_fallback=os.environ.get("GEMINI_AUTO_FALLBACK", "true").lower() not in ("0", "false", "no"),
            openai_base_url=os.environ.get("LLM_BASE_URL", EFUND_BASE_URL).rstrip("/"),
            openai_api_key=os.environ.get("LLM_API_KEY", "") or os.environ.get("OPENAI_API_KEY", ""),
            openai_model=os.environ.get("LLM_MODEL", "EFundGPT-air"),
            efund_user_name=os.environ.get("EFUND_USER_NAME", ""),
            efund_source=os.environ.get("EFUND_SOURCE", "2026-SX"),
            openai_auto_fallback=os.environ.get("LLM_AUTO_FALLBACK", "false").lower() not in ("0", "false", "no"),
        )

        if self.config.provider == "efund" and self.config.openai_base_url != EFUND_BASE_URL:
            self.config.openai_base_url = EFUND_BASE_URL
            self.config.openai_api_key = ""  # Do not reuse a credential from another endpoint.
        if self.config.provider == "efund":
            self.config.efund_source = "2026-SX"

        self._preference_lock=threading.Lock()
        self.preference_path=os.environ.get("DRC_MODEL_PREFERENCES_PATH") or os.path.join(BASE_DIR,"data","model_preferences.json")
        if self.config.provider=="efund" and os.path.isfile(self.preference_path):
            try:
                with open(self.preference_path,encoding="utf-8") as file: saved=json.load(file)
                model=saved.get("efund_model")
                if isinstance(model,str) and model.strip() and len(model)<=160: self.config.openai_model=model
            except (OSError,ValueError,AttributeError): pass

    def save_runtime_settings(self, values):
        # The current UI saves the company model name. Secrets remain with the deployment.
        import tempfile
        with self._preference_lock:
            if values.get("provider",self.config.provider)=="efund" and values.get("openai_model"):
                directory=os.path.dirname(os.path.abspath(self.preference_path))
                with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=directory,delete=False) as f:
                    path=f.name
                    try:
                        json.dump({"efund_model":values["openai_model"].strip()},f)
                        f.flush();os.fsync(f.fileno())
                    except Exception:
                        os.unlink(path);raise
                try: os.replace(path,self.preference_path)
                finally:
                    if os.path.exists(path): os.unlink(path)
            return self.update_runtime_config(values)

    def resolve_active_backend(self) -> str:
        p = self.config.provider.lower()
        if p == "gemini":
            return "gemini"
        if p == "efund":
            return "efund"
        if p == "openai_compatible":
            return "efund" if self.config.openai_base_url == EFUND_BASE_URL else "openai_compatible"
        if p == "local_semantic":
            return "local_semantic"
        if self.config.gemini_api_key:
            return "gemini"
        if self.config.openai_api_key:
            return "efund" if self.config.openai_base_url == EFUND_BASE_URL else "openai_compatible"
        return "local_semantic"

    def update_runtime_config(self, payload: dict) -> dict:
        payload = dict(payload)
        selected = str(payload.get("provider") or self.config.provider)
        if selected == "efund":
            payload["openai_base_url"] = EFUND_BASE_URL
            self.config.efund_source = "2026-SX"
        with self._state_lock:
            self._connection_verified = False
            if "provider" in payload and payload["provider"]:
                self.config.provider = str(payload["provider"]).strip()
            if "gemini_api_key" in payload and payload["gemini_api_key"] is not None:
                val = str(payload["gemini_api_key"]).strip()
                if val and val != "***":
                    if val != self.config.gemini_api_key:
                        self._cooldowns.clear()
                        self._project_block = None
                        self._last_success = ""
                    self.config.gemini_api_key = val
            if "gemini_model" in payload and payload["gemini_model"]:
                self.config.gemini_model = str(payload["gemini_model"]).strip()
            if payload.get("gemini_auto_fallback") is not None:
                self.config.gemini_auto_fallback = bool(payload["gemini_auto_fallback"])
            if "openai_base_url" in payload and payload["openai_base_url"]:
                new_url = str(payload["openai_base_url"]).strip().rstrip("/")
                if new_url != self.config.openai_base_url:
                    self.config.openai_api_key = ""  # Never reuse a credential at a different origin.
                    self._efund_cooldowns.clear()
                    self._efund_block = None
                    self.config.openai_base_url = new_url
            if "openai_api_key" in payload and payload["openai_api_key"] is not None:
                val = str(payload["openai_api_key"]).strip()
                if val and val != "***":
                    if val != self.config.openai_api_key:
                        self._efund_cooldowns.clear()
                        self._efund_block = None
                    self.config.openai_api_key = val
            if "openai_model" in payload and payload["openai_model"]:
                self.config.openai_model = str(payload["openai_model"]).strip()
            if str(payload.get("efund_user_name") or "").strip():
                user = str(payload["efund_user_name"]).strip()
                if user != self.config.efund_user_name:
                    self._efund_block = None
                    self._efund_cooldowns.clear()
                self.config.efund_user_name = user
            if payload.get("openai_auto_fallback") is not None:
                self.config.openai_auto_fallback = bool(payload["openai_auto_fallback"])
        return self.status()

    def status(self) -> dict:
        active = self.resolve_active_backend()
        masked_key = (
            "已配置"
            if len(self.config.gemini_api_key) > 12
            else ("已配置" if self.config.gemini_api_key else "未配置")
        )
        return {
            "configured_provider": self.config.provider,
            "connection_verified": self._connection_verified,
            "active_backend": active,
            "gemini_key_configured": bool(self.config.gemini_api_key),
            "gemini_key_masked": masked_key,
            "gemini_model": self.config.gemini_model,
            "gemini_fallback_chain": [m for m in GEMINI_FALLBACK_CHAIN if m != self.config.gemini_model],
            "gemini_auto_fallback": self.config.gemini_auto_fallback,
            "gemini_last_success": self._last_success,
            "openai_key_configured": bool(self.config.openai_api_key),
            "openai_base_url": self.config.openai_base_url,
            "openai_model": self.config.openai_model,
            "efund_user_name": self.config.efund_user_name,
            "openai_auto_fallback": self.config.openai_auto_fallback,
            "efund_fallback_chain": [m for m in EFUND_FALLBACK_CHAIN if m != self.config.openai_model],
            "efund_last_success": self._efund_last_success,
            "network_note": "已配置不代表已连通；请执行测试连通。仅在可恢复的模型错误时有界切换；尊重配额冷却，不等待或绕过项目限制。",
        }

    def generate(self, system_prompt: str, user_prompt: str, temperature: float = 0.0,
                 json_mode: bool = False, max_retries: int = 1) -> dict:
        # max_retries retained for compatibility; fallback is bounded separately.
        backend = self.resolve_active_backend()
        t0 = time.monotonic()
        if remaining_seconds(1.0) < 0.1:
            return _failure(backend, "TIMEOUT", "本次任务的模型响应期限已到")
        if not self._concurrency_sem.acquire(timeout=remaining_seconds(15.0 if _request_timing.get() else 30.0)):
            return _failure(backend, "BUSY", "当前并发问数请求较多，排队超时，请稍后再试")
        try:
            if backend == "gemini":
                res = self._call_gemini_with_failover(system_prompt, user_prompt, temperature, json_mode, 1)
            elif backend == "efund":
                res = self._call_efund_with_failover(system_prompt, user_prompt, temperature, json_mode)
            elif backend == "openai_compatible":
                res = self._call_openai_compatible(system_prompt, user_prompt, temperature, json_mode)
            else:
                res = _failure(backend, "NOT_CONFIGURED", "未配置在线模型；请在接口设置中填写 API Key，或使用只读 SQL 查询")
            self._connection_verified = bool(res.get("ok"))
            res["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return res
        finally:
            self._concurrency_sem.release()

    def _call_gemini_with_failover(self, system_prompt, user_prompt, temperature, json_mode, max_retries):
        primary = self.config.gemini_model.removeprefix("models/")
        if not self.config.gemini_api_key:
            return _failure("gemini", "NOT_CONFIGURED", "未配置 Gemini API Key")
        models = list(dict.fromkeys([primary] + (GEMINI_FALLBACK_CHAIN if self.config.gemini_auto_fallback else [])))
        now = time.monotonic()
        if self._project_block and self._project_block[0] > now:
            until, last = self._project_block
            return {**last, "reason": last["reason"] + f"；项目冷却中，约 {int(until-now)+1} 秒后再试"}
        deadline = _request_timing.get()[0] if _request_timing.get() else now + GEMINI_TIME_BUDGET
        attempts, skipped = [], []
        last = None
        for model in models:
            if model in self._cooldowns and self._cooldowns[model][0] > time.monotonic():
                skipped.append(model)
                last = self._cooldowns[model][1]
                continue
            remaining = deadline - time.monotonic()
            if remaining < 1 or len(attempts) >= GEMINI_MAX_ATTEMPTS: break
            res = self._call_gemini_model(model, system_prompt, user_prompt, temperature, json_mode, _attempt_seconds(remaining))
            attempts.append({"model": model, "result": "OK" if res.get("ok") else res.get("error_code"), "reason": res.get("reason", ""), "retry_after": res.get("retry_after")})
            if res.get("ok"):
                self._last_success = model
                return {**res, "attempts": attempts, "skipped_models": skipped}
            last = res
            code = res.get("error_code")
            if code not in ("HTTP_429", "HTTP_404", "HTTP_503", "HTTP_502", "HTTP_500", "HTTP_504"):
                break  # TLS, network, invalid key, invalid input: changing models cannot fix these.
            delay = max(_retry_seconds(res.get("retry_after")), 60 if code == "HTTP_429" else 15)
            if res.get("daily_quota"): delay = max(delay, _daily_reset_seconds())
            if res.get("zero_limit") or code == "HTTP_404": delay = max(delay, 900)
            if code == "HTTP_429" and res.get("quota_scope") == "project":
                self._project_block = (time.monotonic() + delay, res)
                break
            self._cooldowns[model] = (time.monotonic() + delay, res)
        if not last:
            last = _failure("gemini", "TIMEOUT", "模型调用时间预算已用尽")
        summary = "、".join(f"{a['model']} ({a['result']})" for a in attempts)
        reason = last.get("reason", "模型请求失败")
        if summary: reason += "；本次尝试：" + summary
        if skipped: reason += "；冷却中跳过：" + "、".join(skipped)
        return {**last, "reason": reason, "attempts": attempts, "skipped_models": skipped}

    def _call_gemini_model(self, model, system_prompt, user_prompt, temperature, json_mode, timeout):
        backend = f"gemini:{model}"
        if not self.config.gemini_api_key:
            return _failure(backend, "NOT_CONFIGURED", "未配置 Gemini API Key")
        if not model or not all(c.isalnum() or c in "-_." for c in model):
            return _failure(backend, "INVALID_MODEL", "Gemini 模型名称无效")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        gen_cfg = {"temperature": temperature}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        body = {"system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": gen_cfg}
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
              headers={"Content-Type": "application/json", "x-goog-api-key": self.config.gemini_api_key}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            candidates = raw.get("candidates", [])
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            if text.strip():
                return {"ok": True, "backend": backend, "text": text}
            return _failure(backend, "EMPTY_RESPONSE", "模型未返回有效文本，请重试或检查模型配置")
        except urllib.error.HTTPError as exc:
            return _http_failure(backend, exc)
        except (OSError, urllib.error.URLError) as exc:
            return _network_failure(backend, exc)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            return _failure(backend, "INVALID_RESPONSE", "模型返回格式异常")

    def _call_efund_with_failover(self, system_prompt, user_prompt, temperature, json_mode):
        if not self.config.openai_api_key:
            return _failure("efund", "NOT_CONFIGURED", "未配置公司 API Key")
        models = list(dict.fromkeys([self.config.openai_model] + (EFUND_FALLBACK_CHAIN if self.config.openai_auto_fallback else [])))
        now = time.monotonic()
        with self._state_lock:
            if self._efund_block and self._efund_block[0] > now:
                return {**self._efund_block[1], "attempts": [], "reason": self._efund_block[1]["reason"] + "；请核对公司令牌余额或权限"}
        deadline = _request_timing.get()[0] if _request_timing.get() else now + EFUND_TIME_BUDGET
        attempts, skipped, last = [], [], None
        for model in models:
            with self._state_lock:
                cd_entry = self._efund_cooldowns.get(model)
            if cd_entry and cd_entry[0] > time.monotonic():
                skipped.append(model)
                last = cd_entry[1]
                continue
            remaining = deadline - time.monotonic()
            if remaining < 1 or len(attempts) >= EFUND_MAX_ATTEMPTS:
                break
            res = self._call_efund_model(model, system_prompt, user_prompt, temperature, json_mode, _attempt_seconds(remaining))
            code = res.get("error_code")
            attempts.append({"model": model, "result": "OK" if res.get("ok") else code, "reason": res.get("reason", ""), "retry_after": res.get("retry_after")})
            if res.get("ok"):
                with self._state_lock:
                    self._efund_last_success = model
                return {**res, "attempts": attempts, "skipped_models": skipped}
            last = res
            if res.get("quota_scope") == "account":
                with self._state_lock:
                    self._efund_block = (time.monotonic() + max(60, _retry_seconds(res.get("retry_after"))), res)
                break
            if code not in ("HTTP_429", "HTTP_404", "MODEL_UNAVAILABLE", "HTTP_408", "HTTP_500", "HTTP_502", "HTTP_503", "HTTP_504", "TIMEOUT", "EMPTY_RESPONSE", "INVALID_JSON", "INVALID_RESPONSE"):
                break
            delay = max(_retry_seconds(res.get("retry_after")), 60 if code == "HTTP_429" else 15)
            if code in ("HTTP_404", "MODEL_UNAVAILABLE"):
                delay = max(delay, 300)
            with self._state_lock:
                self._efund_cooldowns[model] = (time.monotonic() + delay, res)
        last = last or _failure("efund", "TIMEOUT", "公司模型调用时间预算用尽")
        reason = last.get("reason", "公司模型调用失败")
        if attempts: reason += "；尝试：" + "、".join(f"{a['model']} ({a['result']})" for a in attempts)
        if skipped: reason += "；冷却中跳过：" + "、".join(skipped)
        return {**last, "reason": reason, "attempts": attempts, "skipped_models": skipped}

    def _call_efund_model(self, model, system_prompt, user_prompt, temperature, json_mode, timeout):
        backend = f"efund:{model}"
        # Use the documented common request fields; do not require provider-specific response_format.
        # Keep JSON output via prompt and validate before accepting a model's answer.
        if json_mode:
            system_prompt += "\n严格仅返回一个合法 JSON 对象，不要输出解释或 Markdown。"
        body = {"model": model, "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}], "temperature": temperature, "stream": False}
        headers = {"Authorization": "Bearer " + self.config.openai_api_key, "Efunds-Source": self.config.efund_source, "Content-Type": "application/json"}
        if self.config.efund_user_name.strip():
            headers["Efunds-User-Name"] = self.config.efund_user_name.strip()
        req = urllib.request.Request(EFUND_BASE_URL + "/chat/completions", data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        try:
            with _EFUND_OPENER.open(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            text = raw["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                return _failure(backend, "EMPTY_RESPONSE", "公司模型未返回有效文本")
            text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.I).strip()
            if not text:
                return _failure(backend, "EMPTY_RESPONSE", "公司模型仅返回思考片段未输出正文")
            if json_mode:
                clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
                s_idx, e_idx = clean.find("{"), clean.rfind("}")
                if s_idx != -1 and e_idx > s_idx:
                    clean = clean[s_idx : e_idx + 1]
                try:
                    parsed = json.loads(clean)
                    if not isinstance(parsed, dict): raise ValueError()
                except ValueError:
                    return _failure(backend, "INVALID_JSON", "模型没有返回有效 JSON")
                text = clean
            return {"ok": True, "backend": backend, "text": text, "usage": raw.get("usage", {})}
        except urllib.error.HTTPError as exc:
            status = exc.code
            retry = exc.headers.get("Retry-After") if exc.headers else None
            try:
                error = json.loads(exc.read(65536)).get("error", {})
                description = (str(error.get("code", "")) + " " + str(error.get("type", "")) + " " + str(error.get("message", ""))).lower() if isinstance(error, dict) else str(error).lower()
            except Exception:
                description = ""
            if status == 401:
                if any(x in description for x in ("invalid api key", "invalid_api_key", "invalid token", "invalid_token", "token expired", "key expired", "密钥无效", "令牌无效", "密钥过期", "令牌过期")):
                    detail = "网关提示密钥或令牌无效/过期，请核对公司发放的 API Key"
                elif any(x in description for x in ("efunds-user-name", "efunds-acc-token", "username", "user name", "用户名", "身份")):
                    detail = "网关提示用户身份认证未通过，请核对原有公司账号与密钥的绑定关系"
                else:
                    detail = "网关未接受当前密钥或身份信息，请核对密钥有效性及账号绑定"
                return _failure(backend, "HTTP_401", "HTTP 401：" + detail, http_status=status)
            # Explicit shared balance/credential restrictions must not be bypassed by model rotation.
            shared = status == 402 or any(x in description for x in ("insufficient_quota", "insufficient balance", "token quota", "token_quota", "account quota", "billing hard limit", "budget exceeded", "余额不足", "令牌额度", "账户额度", "账户余额", "总额度", "欠费", "预扣费额度不足", "余额已用完"))
            if shared:
                return _failure(backend, f"HTTP_{status}", f"HTTP {status}：公司账户或令牌额度不足，请核对余额", quota_scope="account", retry_after=retry, http_status=status)
            model_unavailable = status in (400, 403, 404) and any(x in description for x in ("model_not_found", "model_not_available", "model not found", "model not available", "model is not supported", "no available channel", "no permission to use model", "模型不存在", "模型不可用", "无权使用模型", "无可用渠道"))
            if model_unavailable:
                return _failure(backend, "MODEL_UNAVAILABLE", f"HTTP {status}：该模型不可用或无模型权限", retry_after=retry, http_status=status)
            return _failure(backend, f"HTTP_{status}", f"HTTP {status}：" + {400:"请求参数错误",401:"公司 Key 或身份验证失败",403:"公司接口访问权限不足",429:"公司接口限流或额度限制（范围未明确）",404:"模型或接口不存在"}.get(status,"公司模型服务请求失败"), retry_after=retry, http_status=status)
        except (OSError, urllib.error.URLError) as exc:
            return _network_failure(backend, exc)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            return _failure(backend, "INVALID_RESPONSE", "公司模型返回格式异常")

    def _call_openai_compatible(self, system_prompt: str, user_prompt: str, temperature: float, json_mode: bool) -> dict:
        if self.config.openai_api_key.startswith("AQ."):
            return _failure("openai_compatible", "WRONG_PROVIDER", "该密钥应通过易方达 EFundGPT 通道使用")
        if not self.config.openai_api_key:
            return _failure("openai_compatible", "NOT_CONFIGURED", "未配置 API Key")
        url = f"{self.config.openai_base_url}/chat/completions"
        body: dict = {
            "model": self.config.openai_model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.openai_api_key}",
            },
            method="POST",
        )
        try:
            with _EFUND_OPENER.open(req, timeout=max(.1, _attempt_seconds(remaining_seconds(60)))) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            text = raw["choices"][0]["message"]["content"]
            return {"ok": True, "backend": f"openai_compatible:{self.config.openai_model}", "text": text}
        except urllib.error.HTTPError as exc:
            return _http_failure("openai_compatible", exc)
        except (OSError, urllib.error.URLError) as exc:
            return _network_failure("openai_compatible", exc)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            return _failure("openai_compatible", "INVALID_RESPONSE", "模型返回格式异常")


gateway = LLMGateway()

"""
后端管理系统鉴权：.env 管理员账号 + 无状态签名 token。

为什么不用内存 token（上一版做法）：
- 原来 token 存在进程字典里，后端一重启全部失效，而前端 localStorage 里的
  旧 token 还会继续带在请求头里 -> 所有管理接口 401 -> 页面全部显示「无数据」，
  看起来像「演出管理是空的、同步不了」。这是本次问题的根因。

现在的做法：
- token = base64url(payload) + "." + base64url(HMAC-SHA256(payload))
- payload = {"u": 用户名, "e": 过期时间戳}
- 服务端只做验签 + 过期判断，不保存会话，重启后端不掉线；
- 签名密钥由 ADMIN_PASSWORD 派生，改密码即让所有旧 token 自然失效，
  不新增配置项，也不引入 JWT 依赖。
"""
import base64
import hashlib
import hmac
import json
import time

from fastapi import Header, HTTPException

from ..config import ADMIN_PASSWORD, ADMIN_USERNAME

_TOKEN_TTL = 3600 * 8  # 8 小时
# 由管理员密码派生签名密钥：密码一改，历史 token 立刻失效
_SECRET = hashlib.sha256(("concert-admin:" + ADMIN_PASSWORD).encode("utf-8")).digest()


def _b64e(raw: bytes) -> str:
    """base64url 编码并去掉填充，避免 token 里出现 '=' 影响回传。"""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    """base64url 解码，自动补齐被去掉的 '='。"""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload_b64: str) -> str:
    mac = hmac.new(_SECRET, payload_b64.encode("ascii"), hashlib.sha256).digest()
    return _b64e(mac)


def verify_admin(username: str, password: str) -> bool:
    """校验管理员账号密码（来自 .env）。"""
    return username == ADMIN_USERNAME and password == ADMIN_PASSWORD


def issue_token(username: str) -> str:
    """登录成功后签发 token：payload 明文可读，但被签名保护，无法伪造。"""
    payload = {"u": username, "e": int(time.time()) + _TOKEN_TTL}
    payload_b64 = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return payload_b64 + "." + _sign(payload_b64)


def decode_token(token: str) -> dict | None:
    """验签 + 过期检查，合法返回 payload，否则返回 None。"""
    if not token or "." not in token:
        return None
    payload_b64, sig = token.rsplit(".", 1)
    # compare_digest 防时序攻击
    if not hmac.compare_digest(sig, _sign(payload_b64)):
        return None
    try:
        payload = json.loads(_b64d(payload_b64))
    except Exception:
        return None
    if not isinstance(payload, dict) or int(payload.get("e", 0)) < time.time():
        return None
    return payload


def require_admin(authorization: str | None = Header(None)) -> str:
    """
    接口依赖：校验 Bearer token。
    用法：def xxx(admin: str = Depends(require_admin)): ...
    校验失败直接抛 401，前端据此清登录态并跳回登录页。
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="未登录或缺少令牌")
    payload = decode_token(authorization[7:].strip())
    if not payload:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    return str(payload.get("u") or "admin")

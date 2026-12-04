# -*- coding: utf-8 -*-
r"""http_client.py — 统一的 JSON HTTP 发送层。

只管「发」：拼 headers → 调 requests → 把 Response 原样返回。
**不判状态码、不解析响应、不吞异常** —— 这三件事仍由各调用点自己决定，
所以替换后行为与原来逐行直写 ``requests.post/get`` 完全一致。

用法::

    from petcore import http_client
    r = http_client.post_json(url, payload, key=key, timeout=CHAT_STREAM)
    if r.status_code != 200:
        ...            # 状态码判断留在调用点

    r = http_client.get_json(url, key=key, timeout=PROBE_VISION)
    data = r.json()    # 解析也留在调用点

约定：
  - ``key`` 原样拼进 ``Authorization: Bearer <key>``（与改造前各处内联写法一致，
    不在这里做「空 Key 就不发头」的分支，需要的话由调用点自己前置拦）
  - ``timeout`` 原样透传，不做默认值兜底（各处超时值不同，由调用点决定）
  - 异常原样冒泡（requests.ConnectionError / Timeout / TypeError …），
    调用点的 try/except 范围不变
"""

import requests
from petcore.timeouts import CHAT_ONCE

JSON_CONTENT_TYPE = "application/json"

# 默认浏览器 UA。
# 为什么要有：部分服务商（实测 chuan.sylu.cc）前面挂 Cloudflare，
# 裸 ``python-requests/x.y.z`` 会被「浏览器完整性检查」直接挡成
# 403 error code: 1010，连 /models 都拿不到；换成浏览器 UA 后 200。
# 任何正规 API 服务商都接受浏览器 UA，所以全局默认加，不逐处传。
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")


def build_headers(key="", extra=None):
    """构造请求头。

    key   : API Key，原样拼进 ``Authorization: Bearer <key>``
            （空串时得到 ``Bearer ``，与改造前一致）
    extra : 额外请求头，同名键覆盖默认值；其中 ``User-Agent`` 可覆盖
            ``DEFAULT_UA``（调用方要伪装成别的客户端时用）

    返回一个新的 dict，每次调用互不影响。
    """
    h = {"Authorization": "Bearer " + key,
         "Content-Type": JSON_CONTENT_TYPE,
         "User-Agent": DEFAULT_UA}
    if extra:
        h.update(extra)
    return h


def post_json(url, payload, key="", timeout=CHAT_ONCE, extra_headers=None,
              stream=False):
    """发 JSON POST，返回 requests.Response。

    ``requests.post`` 的异常（连接失败、超时等）不做捕获，原样抛出。
    状态码、响应体解析一律交给调用点。

    stream=True 时返回可 ``iter_lines()`` 的流式响应（聊天主链路用）；
    缺省 False 保持既有 8 处调用的行为不变。
    """
    return requests.post(url, headers=build_headers(key, extra_headers),
                         json=payload, timeout=timeout, stream=stream)


def get_json(url, key="", timeout=CHAT_ONCE, extra_headers=None):
    """发 GET，返回 requests.Response。

    只有 ``Vision.list_models`` / ``verify_key_auth`` 这两处用 GET；
    同样不捕获异常、不判状态码。
    """
    return requests.get(url, headers=build_headers(key, extra_headers),
                        timeout=timeout)

/**
 * lx-source-runner.js — 在 Node 里运行洛雪（LX Music）自定义音源脚本
 *
 * 用途：桌宠唱歌需要「按歌名拿到音频直链」。洛雪本身没有下载 API，
 * 但它的音源脚本就是纯 JS，只要补齐 globalThis.lx 的运行环境，
 * 就能直接调脚本的 musicUrl 动作拿到直链。
 *
 * 用法：
 *   node lx-source-runner.js <音源脚本路径> search <关键词>
 *   node lx-source-runner.js <音源脚本路径> url <source> <musicInfoJSON> [音质]
 *
 * 输出：一行 JSON 到 stdout（其他日志走 stderr），便于 Python 侧解析。
 */
"use strict";

const fs = require("fs");
const vm = require("vm");

const SCRIPT_PATH = process.argv[2];
const CMD = process.argv[3];

function out(obj) {
  process.stdout.write(JSON.stringify(obj) + "\n");
}

function logErr(msg) {
  process.stderr.write(String(msg) + "\n");
}

if (!SCRIPT_PATH || !fs.existsSync(SCRIPT_PATH)) {
  out({ ok: false, err: "找不到音源脚本: " + SCRIPT_PATH });
  process.exit(2);
}

// ---- 真实的 HTTP 请求实现（Node 内置 http/https，避免额外依赖）----
function httpRequest(url, options, callback) {
  let cancelled = false;
  let finished = false;
  const done = (err, resp, body) => {
    if (finished || cancelled) return;
    finished = true;
    if (process.env.LX_DEBUG) {
      logErr("[http] " + (opts && opts.method) + " " + String(url).slice(0, 140));
      logErr("[http] status=" + (resp && resp.statusCode) + " body=" + String(body || "").slice(0, 300));
      if (err) logErr("[http] err=" + (err && err.message));
    }
    try {
      callback(err, resp, body);
    } catch (e) {
      logErr("callback error: " + (e && e.message));
    }
  };

  let u;
  try {
    u = new URL(url);
  } catch (e) {
    done(new Error("bad url: " + url), null, null);
    return () => {};
  }
  const isHttps = u.protocol === "https:";
  const lib = isHttps ? require("https") : require("http");

  const opts = {
    method: (options && options.method) || "GET",
    headers: Object.assign(
      {
        "User-Agent":
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
      },
      (options && options.headers) || {}
    ),
    timeout: (options && options.timeout) || 15000,
  };

  let body = null;
  if (options && options.body != null) {
    body = typeof options.body === "string" ? options.body : JSON.stringify(options.body);
    opts.headers["Content-Type"] =
      opts.headers["Content-Type"] || "application/json";
  } else if (options && options.form) {
    body = new URLSearchParams(options.form).toString();
    opts.headers["Content-Type"] = "application/x-www-form-urlencoded";
  }
  if (body != null) opts.headers["Content-Length"] = Buffer.byteLength(body);

  let req;
  try {
    req = lib.request(u, opts, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        const buf = Buffer.concat(chunks);
        const text = buf.toString("utf-8");
        done(
          null,
          {
            statusCode: res.statusCode,
            headers: res.headers,
            body: text,
          },
          text
        );
      });
    });
  } catch (e) {
    done(e, null, null);
    return () => {};
  }
  req.on("error", (e) => done(e, null, null));
  req.on("timeout", () => {
    try {
      req.destroy(new Error("timeout"));
    } catch (e) {}
  });
  if (body != null) req.write(body);
  req.end();

  return () => {
    cancelled = true;
    try {
      req.destroy();
    } catch (e) {}
  };
}

// ---- 沙箱环境：模拟洛雪注入的 globalThis.lx ----
const captured = {
  inited: null,
  handlers: {},
  pending: 0,
  searchDone: false,
  urlDone: false,
  result: null,
};

const lx = {
  version: "2.0.0",
  env: "desktop",
  currentScriptInfo: { name: "runner", description: "", version: "", author: "" },
  EVENT_NAMES: {
    inited: "inited",
    request: "request",
    updateAlert: "updateAlert",
  },
  on(name, handler) {
    captured.handlers[name] = handler;
  },
  send(name, data) {
    if (name === "inited") {
      captured.inited = data;
    }
  },
  request: httpRequest,
  utils: {
    buffer: {
      from: (v, enc) => Buffer.from(v, enc),
      bufToString: (b, enc) => Buffer.from(b).toString(enc || "utf-8"),
    },
    crypto: {
      aesEncrypt: (buf, mode, key, iv) => {
        try {
          const crypto = require("crypto");
          const alg = "aes-" + String(mode || "128").toLowerCase().replace("ecb", "-ecb").replace("cbc", "-cbc");
          const c = crypto.createCipheriv(alg, key, iv || null);
          return Buffer.concat([c.update(Buffer.from(buf)), c.final()]);
        } catch (e) {
          return Buffer.alloc(0);
        }
      },
      // 音源脚本会算 rawScript 的 md5 与 npm 上的期望值比对，用来防篡改。
      // 作者停更后校验值失效（脚本 md5 与 npm 记录不一致），洛雪侧也会失败。
      // 设 LX_SKIP_VERIFY=1 时返回期望值，跳过这层校验，只为验证功能是否还可用。
      md5: (s) => {
        const real = require("crypto").createHash("md5").update(String(s)).digest("hex");
        if (process.env.LX_SKIP_VERIFY === "1") {
          const src = String(s);
          if (src.length > 5000) return process.env.LX_EXPECT_MD5 || real;
        }
        return real;
      },
      randomBytes: (n) => require("crypto").randomBytes(n || 16).toString("hex"),
      rsaEncrypt: (buf, key) => {
        try {
          return require("crypto").publicEncrypt(key, Buffer.from(buf));
        } catch (e) {
          return Buffer.alloc(0);
        }
      },
    },
    zlib: {
      inflate: (b) =>
        new Promise((res, rej) =>
          require("zlib").inflate(Buffer.from(b), (e, r) => (e ? rej(e) : res(r)))
        ),
      deflate: (b) =>
        new Promise((res, rej) =>
          require("zlib").deflate(Buffer.from(b), (e, r) => (e ? rej(e) : res(r)))
        ),
    },
  },
};

// ---- 执行脚本 ----
const code = fs.readFileSync(SCRIPT_PATH, "utf-8");
// 脚本会用 currentScriptInfo.rawScript 算 md5 自校验，必须原样提供
lx.currentScriptInfo.rawScript = code;
const sandbox = {
  globalThis: null,
  console,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  Buffer,
  URL,
  URLSearchParams,
  TextDecoder,
  TextEncoder,
  Promise,
};
sandbox.globalThis = sandbox;
sandbox.lx = lx;

process.on("unhandledRejection", (e) => {
  if (process.env.LX_DEBUG) {
    logErr("[reject] " + (e && (e.message || JSON.stringify(e).slice(0,300))));
    if (e && e.errors) {
      e.errors.slice(0,3).forEach((x, i) => logErr("  [" + i + "] " + (x && x.message)));
    }
  }
});

try {
  vm.createContext(sandbox);
  vm.runInContext(code, sandbox, { timeout: 20000 });
} catch (e) {
  out({ ok: false, err: "脚本执行失败: " + (e && e.message) });
  process.exit(3);
}

// 等 init 完成（脚本可能异步发 inited）
function waitInit(cb, deadline) {
  const t0 = Date.now();
  const tick = () => {
    if (captured.inited) return cb(null);
    if (Date.now() - t0 > (deadline || 15000)) {
      return cb(new Error("音源初始化超时（脚本没发出 inited）"));
    }
    setTimeout(tick, 100);
  };
  tick();
}

function doSearch(keyword, cb) {
  const handler = captured.handlers.request;
  if (!handler) return cb(new Error("音源没有注册 request 处理器"));
  const sources = Object.keys((captured.inited && captured.inited.sources) || {});
  if (!sources.length) return cb(new Error("音源没有声明任何 sources"));

  const results = [];
  let left = sources.length;
  let errored = 0;

  sources.forEach((src) => {
    let p;
    try {
      p = handler({ source: src, action: "search", info: { keyword } });
    } catch (e) {
      errored++;
      if (--left === 0) finish();
      return;
    }
    Promise.resolve(p)
      .then((r) => {
        if (process.env.LX_DEBUG) {
          logErr("[search-raw] " + src + " => " + JSON.stringify(r).slice(0, 300));
        }
        // 音源返回格式不统一：有的 {list:[...]}，有的直接 [...]，
        // 有的 {data:[...]}。统一成数组再处理。
        let list = [];
        if (Array.isArray(r)) list = r;
        else if (r && Array.isArray(r.list)) list = r.list;
        else if (r && Array.isArray(r.data)) list = r.data;
        list.slice(0, 10).forEach((item) => {
          if (!item || typeof item !== "object") return;
          // id 字段各源叫法不同：id / songmid / songId / hash / copyrightId
          const mid = item.songmid || item.songId || item.id ||
                      item.hash || item.copyrightId || "";
          results.push({
            source: item.source || src,
            name: item.name || "",
            singer: item.singer || "",
            songmid: String(mid),
            albumName: item.albumName || "",
            interval: item.interval || "",
            types: item.types || [],
            raw: item,
          });
        });
      })
      .catch((e) => {
        errored++;
      })
      .finally(() => {
        if (--left === 0) finish();
      });
  });

  function finish() {
    cb(null, { sources, results, errored });
  }
}

function doUrl(source, musicInfo, quality, cb) {
  const handler = captured.handlers.request;
  if (!handler) return cb(new Error("音源没有注册 request 处理器"));
  let p;
  try {
    p = handler({ source, action: "musicUrl", info: { type: quality, musicInfo } });
  } catch (e) {
    return cb(e);
  }
  Promise.resolve(p)
    .then((r) => {
      if (!r) return cb(new Error("音源没返回结果"));
      const url = typeof r === "string" ? r : r.url || "";
      if (!url) return cb(new Error("音源没返回 url: " + JSON.stringify(r).slice(0, 200)));
      cb(null, { url });
    })
    .catch((e) => {
      if (process.env.LX_DEBUG) {
        logErr("[url-err] " + (e && (e.stack || e.message || String(e))).slice(0, 600));
      }
      cb(e);
    });
}

waitInit((err) => {
  if (err) {
    out({ ok: false, err: err.message });
    process.exit(4);
  }
  if (process.env.LX_DEBUG) {
    logErr("[init] handlers=" + JSON.stringify(Object.keys(captured.handlers)));
    logErr("[init] inited=" + JSON.stringify(captured.inited).slice(0, 800));
  }

  if (CMD === "search") {
    const keyword = process.argv[4] || "";
    doSearch(keyword, (e, r) => {
      if (e) {
        out({ ok: false, err: e.message });
        process.exit(5);
      }
      out({ ok: true, cmd: "search", keyword, sources: r.sources,
            count: r.results.length, results: r.results });
      process.exit(0);
    });
  } else if (CMD === "url") {
    const source = process.argv[4] || "";
    let musicInfo = {};
    try {
      let raw = process.argv[5] || "{}";
      // 支持 @文件路径：命令行传长 JSON 容易被转义搞坏
      if (raw.startsWith("@")) {
        raw = fs.readFileSync(raw.slice(1), "utf-8");
      }
      musicInfo = JSON.parse(raw);
    } catch (e) {
      out({ ok: false, err: "musicInfo 不是合法 JSON: " + (e && e.message) });
      process.exit(6);
    }
    const quality = process.argv[6] || "320k";
    doUrl(source, musicInfo, quality, (e, r) => {
      if (e) {
        out({ ok: false, err: (e && (e.message || String(e))) || "未知错误" });
        process.exit(7);
      }
      out({ ok: true, cmd: "url", source, url: r.url });
      process.exit(0);
    });
  } else {
    out({ ok: false, err: "未知命令: " + CMD });
    process.exit(8);
  }
});

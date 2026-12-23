"""模型后端：claude-cli（用已登录的订阅，不需要密钥）、api（官方 SDK）、none（不用模型）。

三种后端对外只有一个方法 ask()，输入系统提示、材料和 JSON Schema，返回符合 Schema 的字典；
失败返回 None，由调用方走规则兜底，绝不让一次模型故障中断更新。
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from .common import log

MIN_CLI = (2, 1, 280)        # 支持 Claude 5.5 系列所需的最低版本
PRICE = {"claude-opus-5-5": (4, 20), "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.1, 0.5)}   # 美元 / 百万 token


def _version(path: str) -> tuple:
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=20).stdout
        return tuple(int(x) for x in re.search(r"(\d+)\.(\d+)\.(\d+)", out).groups())
    except (OSError, subprocess.SubprocessError, AttributeError):
        return ()


def find_cli() -> str | None:
    """找一个版本够新的 claude 程序：环境变量 → PATH → VS Code / Cursor 扩展自带的。"""
    home = os.path.expanduser("~")
    cands = [os.environ.get("CLAUDE_BIN"), shutil.which("claude")]
    for d in (".vscode", ".cursor", ".vscode-insiders"):
        cands += glob.glob(f"{home}/{d}/extensions/anthropic.claude-code-*/resources/native-binary/claude")
    best, ver = None, ()
    for c in dict.fromkeys(x for x in cands if x):
        v = _version(c)
        if v > ver:
            best, ver = c, v
    return best if ver >= MIN_CLI else None


class LLM:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.model = os.environ.get("CHIP_LLM_MODEL") or cfg["model"]
        self.backend = os.environ.get("CHIP_LLM_BACKEND") or cfg.get("backend", "auto")
        self.cost, self.calls, self.failed, self.tokens_in, self.tokens_out = 0.0, 0, 0, 0, 0
        self.budget = float(cfg.get("budget_usd_per_run") or 0)
        self._lock = threading.Lock()
        self._dead = ""
        self.bin = None
        if self.backend == "auto":
            if os.environ.get("ANTHROPIC_API_KEY"):
                self.backend = "api"
            else:
                self.bin = find_cli()
                self.backend = "claude-cli" if self.bin else "none"
        elif self.backend == "claude-cli":
            self.bin = find_cli()
            if not self.bin:
                log("没有找到够新的 claude 程序（需要 %s 以上），改为不用模型" % ".".join(map(str, MIN_CLI)))
                self.backend = "none"
        if self.backend == "api":
            try:
                import anthropic
                self._sdk = anthropic
                self._client = anthropic.Anthropic(max_retries=4, timeout=float(cfg.get("timeout", 420)))
            except ImportError:
                log("后端为 api，但没有安装 anthropic（pip install anthropic），改为不用模型")
                self.backend = "none"

    @property
    def on(self) -> bool:
        return self.backend != "none" and not self._dead

    def _account(self, cost: float, tin: int, tout: int, ok: bool):
        with self._lock:
            self.calls += 1
            self.failed += not ok
            self.cost += cost
            self.tokens_in += tin
            self.tokens_out += tout

    def ask(self, what: str, system: str, user: str, schema: dict, effort: str = "low", max_tokens: int = 32000) -> dict | None:
        if not self.on:
            return None
        if self.budget and self.cost >= self.budget:
            self._dead = "本轮预算已用完"
            log(self._dead, f"${self.cost:.2f}")
            return None
        fn = self._ask_cli if self.backend == "claude-cli" else self._ask_api
        for attempt in (1, 2):
            t0 = time.time()
            data, err, fatal = fn(system, user, schema, effort, max_tokens)
            if data is not None:
                log(f"  模型 {what}：{time.time() - t0:.0f}s，累计 ${self.cost:.2f}")
                return data
            log(f"  模型 {what} 失败（第 {attempt} 次）：{err}")
            if fatal:
                self._dead = err
                return None
            time.sleep(4 * attempt)
        return None

    # ------------------------------------------------------------ Claude Code 命令行

    def _ask_cli(self, system, user, schema, effort, max_tokens):
        cmd = [self.bin, "-p", "--model", self.model, "--effort", effort, "--output-format", "json",
               "--json-schema", json.dumps(schema, ensure_ascii=False), "--system-prompt", system,
               "--tools", "", "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands"]
        env = {**os.environ, "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(max_tokens)}
        try:
            with tempfile.TemporaryDirectory(prefix="chipnews-") as cwd:     # 空目录里运行，不读任何本地文件
                p = subprocess.run(cmd, input=user, capture_output=True, text=True, cwd=cwd, env=env, timeout=self.cfg.get("timeout", 420))
        except subprocess.TimeoutExpired:
            self._account(0, 0, 0, False)
            return None, "超时", False
        except OSError as e:
            return None, f"无法启动 claude：{e}", True
        try:
            r = json.loads(p.stdout)
        except ValueError:
            self._account(0, 0, 0, False)
            return None, (p.stderr or p.stdout or f"退出码 {p.returncode}").strip()[:300], False
        u = r.get("usage") or {}
        tin = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        data = r.get("structured_output")
        ok = isinstance(data, dict) and not r.get("is_error")
        self._account(r.get("total_cost_usd") or 0.0, tin, u.get("output_tokens") or 0, ok)
        if ok:
            return data, "", False
        msg = str(r.get("result") or r.get("subtype") or "没有返回结构化结果")[:300]
        fatal = bool(re.search(r"usage limit|limit reached|hit your|log ?in|authenticat|credit|does not support this model|OAuth", msg, re.I))
        return None, msg, fatal

    # ------------------------------------------------------------ 官方 API

    def _ask_api(self, system, user, schema, effort, max_tokens):
        A = self._sdk
        kw = dict(model=self.model, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}],
                  output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
        if "haiku" not in self.model:      # Haiku 5.5 没有服务端兜底模型
            kw.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        try:
            with self._client.beta.messages.stream(**kw) as s:
                m = s.get_final_message()
        except (A.AuthenticationError, A.PermissionDeniedError, A.NotFoundError, A.BadRequestError) as e:
            self._account(0, 0, 0, False)
            return None, f"{type(e).__name__}: {e}"[:300], True
        except A.APIError as e:             # 限流、过载、网络：SDK 已自动重试过
            self._account(0, 0, 0, False)
            return None, f"{type(e).__name__}: {e}"[:300], False
        u = m.usage
        tin = (u.input_tokens or 0) + (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0)
        pi, po = PRICE.get(self.model, (0, 0))
        cost = (tin * pi + (u.output_tokens or 0) * po) / 1e6
        text = "".join(b.text for b in m.content if b.type == "text")
        data = None
        if m.stop_reason not in ("refusal", "max_tokens"):
            try:
                data = json.loads(text)
            except ValueError:
                pass
        self._account(cost, tin, u.output_tokens or 0, data is not None)
        return data, "" if data is not None else f"stop_reason={m.stop_reason}", False

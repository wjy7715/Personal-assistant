"""Create local-only secrets for the WeChat Official Account test callback.

The script never prints the generated values.  It can put one requested value
on the Windows clipboard so the account owner can paste it into the test-account
console without sharing it in chat.
"""

from __future__ import annotations

import argparse
import secrets
import subprocess
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT_DIR / ".env"
DEFAULTS = {
    "ASSISTANT_WECHAT_OFFICIAL_ADAPTER": "configured",
    "WECHAT_OFFICIAL_TEST_MODE": "true",
    "WECHAT_OFFICIAL_TOKEN": None,
    "WECHAT_OFFICIAL_BOOTSTRAP_CODE": None,
    "WECHAT_OFFICIAL_AUTO_REPLY_ENABLED": "false",
    "WECHAT_OFFICIAL_APP_ID": "",
    "WECHAT_OFFICIAL_APP_SECRET": "",
}


def generate_wechat_token() -> str:
    """Return a platform-compatible 32-character, letter/digit-only Token."""
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "pa" + "".join(secrets.choice(alphabet) for _ in range(30))


def _read_values(content: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in content.splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def initialise(rotate_token: bool = False, enable_auto_reply: bool = False) -> dict[str, str]:
    content = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    values = _read_values(content)
    resolved = dict(DEFAULTS)
    resolved["WECHAT_OFFICIAL_TOKEN"] = generate_wechat_token() if rotate_token else values.get("WECHAT_OFFICIAL_TOKEN") or generate_wechat_token()
    resolved["WECHAT_OFFICIAL_BOOTSTRAP_CODE"] = values.get("WECHAT_OFFICIAL_BOOTSTRAP_CODE") or secrets.token_urlsafe(24)
    if enable_auto_reply:
        resolved["WECHAT_OFFICIAL_AUTO_REPLY_ENABLED"] = "true"

    lines = content.splitlines()
    updated_keys: set[str] = set()
    for index, line in enumerate(lines):
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key = line.split("=", 1)[0].strip()
        if key in resolved:
            existing = values.get(key, "")
            should_replace = (key == "WECHAT_OFFICIAL_TOKEN" and rotate_token) or (
                key == "WECHAT_OFFICIAL_AUTO_REPLY_ENABLED" and enable_auto_reply
            )
            value = resolved[key] if should_replace else existing or resolved[key]
            lines[index] = f"{key}={value}"
            updated_keys.add(key)
    for key, default in resolved.items():
        if key not in updated_keys:
            lines.append(f"{key}={default}")
    ENV_PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return {key: _read_values(ENV_PATH.read_text(encoding="utf-8"))[key] for key in resolved}


def copy_to_clipboard(value: str) -> None:
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
        input=value,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError("Unable to copy the requested value to the clipboard")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--copy", choices=("token", "binding-code"))
    parser.add_argument("--rotate-token", action="store_true")
    parser.add_argument("--enable-auto-reply", action="store_true")
    args = parser.parse_args()
    values = initialise(rotate_token=args.rotate_token, enable_auto_reply=args.enable_auto_reply)
    if args.copy == "token":
        copy_to_clipboard(values["WECHAT_OFFICIAL_TOKEN"])
        print("本机配置已创建；微信公众号 Token 已复制到剪贴板。")
    elif args.copy == "binding-code":
        copy_to_clipboard(values["WECHAT_OFFICIAL_BOOTSTRAP_CODE"])
        print("本机配置已创建；绑定码已复制到剪贴板。")
    else:
        print("本机配置已创建；未显示任何密钥。")

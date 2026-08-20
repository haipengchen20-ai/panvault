from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
import json
import subprocess
from pathlib import PurePosixPath

import httpx
from django.core.exceptions import ValidationError
from django.utils import timezone


@dataclass(frozen=True)
class DriveItem:
    remote_id: str
    path: str
    name: str
    item_type: str
    size: int
    created_at: datetime


@dataclass(frozen=True)
class TransferResult:
    status: str
    remote_path: str = ""
    task_id: str = ""
    message: str = ""


class DriveProvider(Protocol):
    def transfer(self, *, share_url: str, extract_code: str, target_directory: str) -> TransferResult: ...
    def list_items(self, *, root_path: str, recursive: bool) -> list[DriveItem]: ...
    def get_item(self, *, remote_id: str, path: str) -> DriveItem: ...
    def delete(self, *, path: str) -> bool: ...


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, manual_review: bool = False):
        super().__init__(message)
        self.retryable = retryable
        self.manual_review = manual_review


class BdpanCliProvider:
    """Application-directory adapter backed by the repository's bdpan skill."""

    def __init__(self, *, executable="bdpan", config_path="", runner=subprocess.run):
        self.executable = executable
        self.config_path = config_path
        self.runner = runner

    def _run(self, arguments):
        command = [self.executable]
        if self.config_path:
            command += ["--config-path", self.config_path]
        command += arguments + ["--no-check-update"]
        completed = self.runner(command, capture_output=True, text=True, encoding="utf-8", timeout=120, shell=False)
        if completed.returncode:
            raise ProviderError(completed.stderr.strip() or "bdpan command failed")
        try:
            return json.loads(completed.stdout)
        except ValueError as exc:
            raise ProviderError("bdpan returned invalid JSON") from exc

    def transfer(self, *, share_url, extract_code, target_directory):
        arguments = ["transfer", share_url]
        if extract_code:
            arguments += ["-p", extract_code]
        arguments += ["-d", target_directory, "--json"]
        payload = self._run(arguments)
        status = payload.get("status", "")
        if status == "submitted":
            return TransferResult(status="submitted", remote_path=payload.get("remote_path", ""), task_id=str(payload.get("task_id", "")))
        return TransferResult(status="succeeded", remote_path=payload.get("remote_path", ""), message=payload.get("message", ""))

    def list_items(self, *, root_path, recursive):
        payload = self._run(["ls", root_path, "--json"])
        rows = payload.get("items", payload) if isinstance(payload, dict) else payload
        items = []
        for row in rows:
            created = row.get("server_ctime") or row.get("server_mtime") or timezone.now().isoformat()
            items.append(DriveItem(str(row["fs_id"]), row["path"], row.get("server_filename") or row.get("name"), "folder" if row.get("isdir") else "file", int(row.get("size", 0)), datetime.fromisoformat(created) if isinstance(created, str) else datetime.fromtimestamp(int(created), tz=timezone.get_current_timezone())))
        return items

    def get_item(self, *, remote_id, path):
        for item in self.list_items(root_path=str(PurePosixPath(path).parent), recursive=False):
            if item.remote_id == remote_id and item.path == path:
                return item
        raise ProviderError("删除目标已变化")

    def delete(self, *, path):
        payload = self._run(["rm", path, "--json"])
        return payload.get("status") in ("ok", "success")


class BaiduApiProvider:
    """Small, validated adapter around Baidu's OAuth-backed xpan endpoints."""

    API_ROOT = "https://pan.baidu.com/rest/2.0/xpan"

    def __init__(self, access_token: str, *, client: httpx.Client | None = None):
        if not access_token:
            raise ValidationError("Missing Baidu access token")
        self.access_token = access_token
        self.client = client or httpx.Client(timeout=30.0, follow_redirects=False)

    def _request(self, method: str, url: str, **kwargs):
        params = {**kwargs.pop("params", {}), "access_token": self.access_token}
        try:
            response = self.client.request(method, url, params=params, **kwargs)
            response.raise_for_status()
            payload = response.json()
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderError("百度网盘网络请求失败", retryable=True) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("百度网盘响应无效") from exc
        errno = int(payload.get("errno", 0))
        if errno:
            if errno in (13072, 13073):
                raise ProviderError("已达到单次转存数量上限", manual_review=True)
            if errno in (429, 31034, 111):
                raise ProviderError("百度网盘请求受到限流", retryable=True)
            raise ProviderError(f"百度网盘错误 {errno}")
        return payload

    def list_items(self, *, root_path: str, recursive: bool) -> list[DriveItem]:
        method = "listall" if recursive else "list"
        page = 1
        items = []
        while True:
            payload = self._request("GET", f"{self.API_ROOT}/file", params={"method": method, "path": root_path, "page": page, "num": 1000})
            rows = payload.get("list", [])
            for row in rows:
                timestamp = row.get("server_ctime") or row.get("server_mtime") or int(timezone.now().timestamp())
                items.append(DriveItem(remote_id=str(row["fs_id"]), path=row["path"], name=row["server_filename"], item_type="folder" if row.get("isdir") else "file", size=int(row.get("size", 0)), created_at=datetime.fromtimestamp(int(timestamp), tz=timezone.get_current_timezone())))
            if len(rows) < 1000 or page >= 100:
                break
            page += 1
        return items

    def get_item(self, *, remote_id: str, path: str) -> DriveItem:
        payload = self._request("GET", f"{self.API_ROOT}/multimedia", params={"method": "filemetas", "fsids": f"[{remote_id}]"})
        rows = payload.get("list", [])
        if not rows or rows[0].get("path") != path:
            raise ProviderError("删除目标已变化")
        row = rows[0]
        timestamp = row.get("server_ctime") or row.get("server_mtime")
        return DriveItem(str(row["fs_id"]), row["path"], row["server_filename"], "folder" if row.get("isdir") else "file", int(row.get("size", 0)), datetime.fromtimestamp(int(timestamp), tz=timezone.get_current_timezone()))

    def delete(self, *, path: str) -> bool:
        payload = self._request("POST", f"{self.API_ROOT}/file", params={"method": "filemanager", "opera": "delete"}, data={"async": 0, "filelist": __import__("json").dumps([path])})
        return int(payload.get("errno", 0)) == 0

    def transfer(self, *, share_url: str, extract_code: str, target_directory: str) -> TransferResult:
        raise ProviderError("官方分享转存接口需要在开放平台审核后配置具体能力", manual_review=True)


class BrowserDeletionProvider:
    """Fail-closed Playwright boundary for explicitly confirmed full-drive deletes."""

    def __init__(self, *, profile_path, screenshot_path):
        self.profile_path = profile_path
        self.screenshot_path = screenshot_path

    def delete(self, *, path: str) -> bool:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch_persistent_context(str(self.profile_path), headless=True)
            page = browser.new_page()
            try:
                page.goto("https://pan.baidu.com/disk/main", wait_until="domcontentloaded", timeout=30000)
                if "login" in page.url or page.locator("text=扫码登录").count():
                    raise ProviderError("百度网页登录已失效，请重新扫码")
                raise ProviderError("全盘删除选择器尚未针对当前百度网页版本完成校准")
            except Exception:
                page.screenshot(path=str(self.screenshot_path), full_page=False)
                raise
            finally:
                browser.close()

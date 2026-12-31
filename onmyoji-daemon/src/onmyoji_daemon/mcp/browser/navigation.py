"""Controles da aba remota disponíveis ao operador da conversa."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import re
from urllib.parse import unquote, urlsplit

from .configuration import BrowserError, origin, public_url


_SAFE_SEGMENT = re.compile(r"[a-zA-Z][a-zA-Z0-9._~-]{0,31}")
_PRIVATE_SEGMENT = re.compile(
    r"(?:auth|oauth|sso|saml|login|sign[-_]?in|callback|reset|recover|password|token|verify|invite|confirm)", re.I,
)
_HIGHLIGHTS = """
({query, index}) => {
    const all = 'onmyoji-find-all', current = 'onmyoji-find-current';
    const sheetName = '__onmyojiFindSheet';
    CSS.highlights.delete(all);
    CSS.highlights.delete(current);
    if (!query) {
        const sheet = window[sheetName];
        if (sheet) document.adoptedStyleSheets = document.adoptedStyleSheets.filter(value => value !== sheet);
        delete window[sheetName];
        return {total: 0};
    }
    if (!document.body) return {total: 0};
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const escaped = [...query].map(char => String.fromCharCode(92) + 'u{' + char.codePointAt(0).toString(16) + '}').join('');
    const match = new RegExp(escaped, 'giu');
    const ranges = [];
    let visited = 0;
    for (let node = walker.nextNode(); node && ranges.length < 1000 && visited++ < 40000; node = walker.nextNode()) {
        const parent = node.parentElement;
        if (!parent || parent.closest('script,style,noscript,textarea,select,[hidden]')
            || getComputedStyle(parent).visibility !== 'visible') continue;
        for (const found of node.data.matchAll(match)) {
            const range = new Range();
            range.setStart(node, found.index);
            range.setEnd(node, found.index + found[0].length);
            if (!range.getClientRects().length) continue;
            ranges.push(range);
            if (ranges.length === 1000) break;
        }
    }
    if (ranges.length) {
        if (!window[sheetName]) {
            const sheet = new CSSStyleSheet();
            sheet.replaceSync('::highlight(onmyoji-find-all) { background-color: #ffe16b; color: #151515; }'
                + '::highlight(onmyoji-find-current) { background-color: #ff983b; color: #151515; }');
            document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
            window[sheetName] = sheet;
        }
        CSS.highlights.set(all, new Highlight(...ranges));
        if (index !== null) {
            index = (index % ranges.length + ranges.length) % ranges.length;
            const range = ranges[index];
            const highlight = new Highlight(range);
            highlight.priority = 1;
            CSS.highlights.set(current, highlight);
            const rect = range.getBoundingClientRect();
            if (rect.top < 0 || rect.bottom > innerHeight || rect.left < 0 || rect.right > innerWidth) {
                range.startContainer.parentElement.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
                const centered = range.getBoundingClientRect();
                if (centered.top < 0 || centered.bottom > innerHeight) {
                    scrollBy({top: centered.top - innerHeight / 2, behavior: 'instant'});
                }
            }
        }
    }
    return {total: ranges.length, index: ranges.length ? index + 1 : 0};
}
"""


def viewer_address(url: str, secrets: list[str]) -> tuple[str, bool]:
    base = public_url(url)
    if not base:
        return "", False
    parsed = urlsplit(url)
    path = parsed.path or "/"
    decoded = unquote(path)
    segments = path.strip("/").split("/") if path.strip("/") else []
    private = (
        any(secret and secret in decoded for secret in secrets)
        or any(not _SAFE_SEGMENT.fullmatch(segment) or re.search(r"\d{4}", segment) for segment in segments)
        or any(_PRIVATE_SEGMENT.search(segment) for segment in segments)
    )
    return base + ("" if private else path), bool(private or parsed.query or parsed.fragment)


class BrowserNavigation:
    def __init__(self, page, protocol, main_frame: str):
        self.page = page
        self.protocol = protocol
        self.main_frame = main_frame
        self.loading = False
        self.document = 0
        self.pending = None
        self.error = None
        self.find_query = ""
        self.find_context = None
        self.find_index = 0
        self.cleaning = None
        protocol.on("Page.frameStartedLoading", lambda event: self._loading(event, True))
        protocol.on("Page.frameStoppedLoading", lambda event: self._loading(event, False))
        protocol.on("Page.frameNavigated", self._document_changed)

    @classmethod
    async def open(cls, page):
        protocol = await page.context.new_cdp_session(page)
        tree = await protocol.send("Page.getFrameTree")
        view = cls(page, protocol, tree["frameTree"]["frame"]["id"])
        await protocol.send("Page.enable")
        return view

    def _loading(self, event, loading):
        if event["frameId"] == self.main_frame:
            self.loading = loading

    @property
    def busy(self):
        return self.loading or self.pending is not None and not self.pending.done()

    async def _history(self, allowed_origins):
        history = await self.protocol.send("Page.getNavigationHistory")
        index = history["currentIndex"]
        entries = history["entries"]

        def selectable(entry):
            base = public_url(entry["url"])
            return base and (allowed_origins is None or base in allowed_origins)

        return ([entry for entry in reversed(entries[:index]) if selectable(entry)],
                [entry for entry in entries[index + 1:] if selectable(entry)])

    async def snapshot(self, allowed_origins, secrets, *, history=True):
        address, trimmed = viewer_address(self.page.url, secrets)
        result = {"address": address, "trimmed": trimmed, "loading": self.busy,
                  "document": self.document, "error": self.error}
        if history:
            back, forward = await self._history(allowed_origins)
            result.update(back=self._summaries(back, secrets), forward=self._summaries(forward, secrets))
        return result

    @staticmethod
    def _summaries(entries, secrets):
        return [{"id": entry["id"], "address": viewer_address(entry["url"], secrets)[0]} for entry in entries[:8]]

    async def navigate(self, payload, allowed_origins, check):
        command = payload["command"]
        if command == "stop":
            await self.protocol.send("Page.stopLoading")
            if self.pending:
                self.pending.cancel()
            self.loading = False
            self.error = None
            return
        if self.busy:
            raise BrowserError("navigation_busy", 409)
        if command == "go":
            url = payload["url"]
            if allowed_origins is not None and origin(url) not in allowed_origins:
                raise BrowserError("navigation_origin_denied", 403)
            method, parameters = "Page.navigate", {"url": url}
        elif command == "reload":
            method, parameters = "Page.reload", {}
        else:
            back, forward = await self._history(allowed_origins)
            if command == "history":
                entry = next((entry for entry in back + forward if entry["id"] == payload["entry"]), None)
            else:
                entries = back if command == "back" else forward
                entry = entries[0] if entries else None
            if entry is None:
                raise BrowserError("navigation_entry_missing", 409)
            method, parameters = "Page.navigateToHistoryEntry", {"entryId": entry["id"]}
        self.discard_find()
        self.error = None
        self.pending = asyncio.create_task(self._send(method, parameters, check))

    async def _send(self, method, parameters, check):
        try:
            check()
            async with asyncio.timeout(20):
                result = await self.protocol.send(method, parameters)
            if result.get("errorText") not in (None, "net::ERR_ABORTED") or result.get("isDownload"):
                self.error = "navigation_failed"
        except BrowserError as error:
            self.error = error.code
        except TimeoutError:
            self.error = "browser_timeout"
        except Exception:
            self.error = "navigation_failed"

    async def _evaluate(self, query="", index=None):
        # O contexto isolado usa as APIs do Chrome sem reutilizar funções da página.
        context = self.find_context
        if context is None:
            world = await self.protocol.send("Page.createIsolatedWorld", {
                "frameId": self.main_frame, "worldName": "onmyoji-find",
            })
            context = self.find_context = world["executionContextId"]
        result = await self.protocol.send("Runtime.evaluate", {
            "contextId": context, "returnByValue": True,
            "expression": f"({_HIGHLIGHTS})({json.dumps({'query': query, 'index': index})})",
        })
        if "exceptionDetails" in result or "value" not in result["result"]:
            raise BrowserError("find_unavailable")
        return result["result"]["value"]

    async def find(self, payload):
        if self.cleaning:
            await self.cleaning
        if payload.get("command") == "clear":
            await self._clear_find()
            return {"index": 0, "total": 0}
        if self.busy:
            raise BrowserError("navigation_busy", 409)
        if "query" in payload:
            self.find_query = payload["query"]
            self.find_index = 0
        if not self.find_query:
            return {"index": 0, "total": 0}
        offset = {"previous": -1, "next": 1}.get(payload.get("command"), 0)
        result = await self._evaluate(self.find_query, self.find_index + offset)
        self.find_index = max(0, result.get("index", 0) - 1)
        return {"index": result.get("index", 0), "total": result["total"]}

    def _document_changed(self, event):
        frame = event["frame"]
        if "parentId" not in frame:
            self.main_frame = frame["id"]
            self.document += 1
            self.find_context = None
            self.find_query = ""
            self.find_index = 0

    async def _clear_find(self):
        if self.find_context:
            with suppress(Exception):
                async with asyncio.timeout(2):
                    await self._evaluate()
        self.find_query = ""
        self.find_index = 0

    def discard_find(self):
        if self.find_context and (self.cleaning is None or self.cleaning.done()):
            self.cleaning = asyncio.create_task(self._clear_find())

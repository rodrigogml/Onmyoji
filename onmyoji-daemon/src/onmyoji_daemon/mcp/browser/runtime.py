"""Executa o Chrome e mantém o estado sensível dentro do serviço do Gateway."""

from __future__ import annotations

import asyncio
from base64 import b64encode
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any
from urllib.parse import quote, quote_plus

from ..artifacts import reject_links
from ..credentials.keepass import CredentialError
from ..credentials.profile_lock import vault_catalog_revision
from .configuration import BrowserError, origin, public_url
from .dependencies import BrowserDependencies
from .navigation import BrowserNavigation
from .network import BrowserProxy


VIEWPORT = {"width": 1280, "height": 800}
VIEWER_LEASE_SECONDS = 12
AGENT_ACTIVITY_SECONDS = 8
SENSITIVE_FIELDS = ('input[type="password"],input[autocomplete~="one-time-code" i],'
                    'input[autocomplete~="current-password" i],input[autocomplete~="new-password" i]')
_EDITABLE = 'input:not([type="hidden"]),textarea,[contenteditable]:not([contenteditable="false"])'
_TARGET = """e => {
 if (!e.getClientRects().length || e.closest('[inert]')) return null;
 const label = e.getAttribute('aria-label') || e.labels?.[0]?.innerText ||
   e.getAttribute('placeholder') || e.innerText || e.getAttribute('name') || '';
 return {label: label.trim().slice(0, 160), tag: e.localName, type: e.type || ''};
 }"""
_ELEMENTS = 'a[href],button,input:not([type=hidden]),textarea,select,[role=button]'
_VISIBLE = "e => e.getClientRects().length > 0 && !e.closest('[inert]')"
_FORM_DATA = """(e, submit) => {
 const form = submit.form || submit.closest('form');
 const own = e.form || e.closest('form');
 return {url: e.ownerDocument.URL, same: own === form,
         action: submit.getAttribute('formaction') ? submit.formAction : form?.action || e.ownerDocument.URL,
         native: !!form && ['submit', 'image'].includes(submit.type),
         method: submit.getAttribute('formmethod') ? submit.formMethod : form?.method,
         tag: e.localName, type: e.type, readonly: !!e.readOnly, disabled: !!e.disabled};
 }"""
_PICK = """([x, y]) => {
 const hit = document.elementFromPoint(x, y);
 if (!hit) return null;
 const e = hit.closest('input,textarea,button,a,select,iframe,[role=button]') || hit;
 const path = (node) => {
   if (node.id) {
     const selector = '#' + CSS.escape(node.id);
     if (document.querySelectorAll(selector).length === 1) return selector;
   }
   if (node.name) {
     const selector = node.localName + '[name="' + CSS.escape(node.name) + '"]';
     if (document.querySelectorAll(selector).length === 1) return selector;
   }
   const parts = [];
   for (; node && node.nodeType === 1; node = node.parentElement) {
     const siblings = Array.from(node.parentElement?.children || []).filter(x => x.localName === node.localName);
     parts.unshift(node.localName + (siblings.length > 1 ? ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')' : ''));
   }
   return parts.join(' > ');
 };
 const rect = e.getBoundingClientRect();
 const form = e.form || e.closest('form');
 return {selector: path(e), tag: e.localName, left: rect.left + e.clientLeft, top: rect.top + e.clientTop,
         action: e.getAttribute('formaction') ? e.formAction : form?.action || document.URL};
 }"""


def _redact(text: str, values: list[str]) -> str:
    for value in values:
        if value:
            for encoded in {value, quote(value, safe=""), quote_plus(value)}:
                text = text.replace(encoded, "•••")
    return text


def live_value(root: Path, reference: dict, field: str) -> dict:
    """Resolve um UUID em memória usando a configuração vigente do KeePass."""
    from ..credentials.vault_browser import VaultBrowser

    return VaultBrowser(root).reveal(reference["profile"], revision=vault_catalog_revision(root),
                                     entry_id=reference["entry"], field=field)


@dataclass(eq=False)
class BrowserSession:
    key: tuple[str, ...]
    owner: str
    page: Any
    context: Any
    proxy: BrowserProxy
    temporary: Any = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_used: float = field(default_factory=time.monotonic)
    agent_working: bool = False
    agent_last_used: float | None = None
    viewers: dict[str, float] = field(default_factory=dict)
    control: str | None = None
    private: bool = False
    suspended: bool = False
    casting: bool = False
    cast_generation: int = 0
    latest: str | None = None
    sequence: int = 0
    redact: list[str] = field(default_factory=list, repr=False)
    targets: dict = field(default_factory=dict)
    navigation: BrowserNavigation | None = None

    def clear_control(self) -> None:
        self.control = None
        self.suspended = False
        if self.navigation:
            self.navigation.discard_find()

    def expire_viewers(self, now: float) -> None:
        self.viewers = {key: expiry for key, expiry in self.viewers.items() if expiry > now}
        if self.control is not None and self.control not in self.viewers:
            self.clear_control()

    def activity(self, now: float) -> str:
        if self.control or self.suspended:
            return "paused"
        if self.agent_working or (self.agent_last_used is not None and now - self.agent_last_used < AGENT_ACTIVITY_SECONDS):
            return "active"
        return "idle"

    def clear_frame(self) -> None:
        self.latest = None
        self.sequence += 1

    def remember_secret(self, value: str) -> None:
        if value:
            if value in self.redact:
                self.redact.remove(value)
            self.redact.append(value)
            del self.redact[:-24]

    async def stop_cast(self) -> None:
        self.clear_frame()
        self.cast_generation += 1
        if self.casting:
            self.casting = False
            with suppress(Exception):
                async with asyncio.timeout(2):
                    await self.page.screencast.stop()

    async def close(self) -> None:
        await self.stop_cast()
        self.redact.clear()
        with suppress(Exception):
            await self.context.close()
        await self.proxy.close()
        if self.temporary:
            with suppress(OSError):
                self.temporary.cleanup()


class BrowserRuntime:
    """Mantém as APIs assíncronas do Playwright em um loop dedicado."""

    def __init__(self, root: Path, workspace: Path):
        self.root = root
        self.dependencies = BrowserDependencies(root)
        self.profiles = workspace.resolve() / ".onmyoji" / "browser"
        self.scratch = root / "tmp" / "browser-runtime"
        self.loop = None
        self.thread = None
        self.guard = threading.Lock()
        self.driver = None
        self.sessions: dict[tuple, BrowserSession] = {}
        self.selected: dict[str, BrowserSession] = {}
        self.starting = None
        self.closed = False

    def submit(self, method, *arguments, timeout: float = 55):
        with self.guard:
            if self.closed:
                raise BrowserError("browser_unavailable", 503)
            if self.loop is None:
                self.loop = asyncio.new_event_loop()
                self.thread = threading.Thread(target=self._run, daemon=True, name="onmyoji-browser")
                self.thread.start()
            future = asyncio.run_coroutine_threadsafe(method(*arguments), self.loop)
        try:
            return future.result(timeout)
        except FutureTimeout:
            future.cancel()
            raise BrowserError("browser_timeout", 503) from None

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.create_task(self._sweep())
        try:
            self.loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self.loop.close()

    async def _sweep(self):
        while True:
            await asyncio.sleep(5)
            now = time.monotonic()
            for session in tuple(self.sessions.values()):
                if session.lock.locked():
                    continue
                async with session.lock:
                    session.expire_viewers(now)
                    if not session.viewers and session.casting:
                        await session.stop_cast()
                    if not session.viewers and now - session.last_used > 300:
                        await self._remove(session)

    async def _remove(self, session: BrowserSession) -> None:
        self.sessions.pop(session.key, None)
        if self.selected.get(session.owner) is session:
            self.selected.pop(session.owner, None)
        await session.close()

    async def invalidate(self, keys: set[tuple] | None = None) -> None:
        for session in tuple(self.sessions.values()):
            if keys is not None and session.key not in keys:
                continue
            async with session.lock:
                if self.sessions.get(session.key) is session:
                    await self._remove(session)

    async def release_lane(self, owner: str) -> None:
        for session in tuple(self.sessions.values()):
            if session.owner == owner:
                async with session.lock:
                    if self.sessions.get(session.key) is session:
                        await self._remove(session)

    async def revoke(self, project: str | None, conversation: str | None):
        keys = {
            session.key for session in self.sessions.values()
            if (project is not None and session.key[0] in {"public", "portal"} and session.key[1] == project)
            or (conversation is not None and session.owner.startswith(conversation + ":"))
        }
        await self.invalidate(keys)

    async def _shutdown(self) -> None:
        await self.invalidate()
        if self.driver:
            await self.driver.stop()
            self.driver = None

    def close(self):
        with self.guard:
            if self.closed:
                return
            self.closed = True
            if self.loop is None:
                return
            shutdown = asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop)
        try:
            shutdown.result(10)
        except (TimeoutError, RuntimeError):
            shutdown.cancel()
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(3)

    def started(self) -> bool:
        with self.guard:
            return self.loop is not None and not self.closed

    def retire(self, operation, *arguments) -> None:
        """Agenda o encerramento mesmo quando o navegador ocupa a aba."""
        with self.guard:
            if self.loop is not None and not self.closed:
                asyncio.run_coroutine_threadsafe(operation(*arguments), self.loop)

    async def _browser(self):
        if self.starting is None:
            self.starting = asyncio.Lock()
        async with self.starting:
            if self.driver is None:
                self.dependencies.load_playwright()
                from playwright.async_api import async_playwright

                if any(os.environ.get(name) for name in ("PWDEBUG", "PLAYWRIGHT_DEBUG", "DEBUG")):
                    raise BrowserError("browser_debug_enabled", 503)
                self.driver = await async_playwright().start()
        return self.driver.chromium

    async def session(self, owner: str, key: tuple, portal: dict | None, check) -> BrowserSession:
        if self.starting is None:
            await self._browser()
        async with self.starting:
            check()
            self._check_selection(owner, key)
            current = self.sessions.get(key)
            if current:
                if current.owner != owner:
                    raise BrowserError("browser_busy", 409)
                if not current.page.is_closed():
                    self.selected[owner] = current
                    return current
                await self._remove(current)
            if len(self.sessions) >= 12:
                raise BrowserError("browser_capacity", 503)
        browser = await self._browser()
        # A trava de abertura cobre o perfil em disco e a associação da sessão.
        async with self.starting:
            check()
            self._check_selection(owner, key)
            if key in self.sessions:
                current = self.sessions[key]
                if current.owner != owner:
                    raise BrowserError("browser_busy", 409)
                self.selected[owner] = current
                return current
            return await self._launch(browser, owner, key, portal, check)

    def _check_selection(self, owner: str, key: tuple) -> None:
        current = self.selected.get(owner)
        if current is None or current.key == key or current.page.is_closed():
            return
        if not current.lock.locked():
            current.expire_viewers(time.monotonic())
        if current.control or current.suspended:
            raise BrowserError("browser_paused", 409)

    async def _launch(self, browser, owner: str, key: tuple, portal: dict | None, check) -> BrowserSession:
        persistent = key[0] == "portal"
        reject_links(self.scratch)
        self.scratch.mkdir(parents=True, exist_ok=True)
        temporary = None
        if persistent:
            directory = self.profiles.joinpath(*key[1:])
            reject_links(directory)
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            with suppress(FileExistsError):
                with (self.profiles / ".gitignore").open("x", encoding="utf-8") as ignore:
                    ignore.write("*\n")
        else:
            temporary = TemporaryDirectory(prefix="profile-", dir=self.scratch)
            directory = Path(temporary.name).resolve()
            if directory.parent != self.scratch.resolve():
                raise BrowserError("invalid_browser_profile")
        proxy = BrowserProxy(portal["origins"] if portal else None)
        context = None
        try:
            settings = await proxy.start()
            executable = self.dependencies.load_playwright()
            chrome_environment = {**os.environ, "TMP": str(self.scratch), "TEMP": str(self.scratch),
                                  "TMPDIR": str(self.scratch)}
            context = await browser.launch_persistent_context(
                str(directory), executable_path=str(executable), headless=True, proxy=settings, viewport=VIEWPORT,
                service_workers="block", accept_downloads=False, timeout=12000, env=chrome_environment,
                args=["--proxy-bypass-list=<-loopback>", "--disable-quic", "--disable-sync",
                      "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                      "--disable-background-networking"],
            )
            async def route_request(route):
                await self._route(route, proxy.origins)

            await context.route("**/*", route_request)
            page = context.pages[0] if context.pages else await context.new_page()
            context.on("page", lambda popup: asyncio.create_task(popup.close()))
            check()
            self._check_selection(owner, key)
            current = BrowserSession(key, owner, page, context, proxy, temporary)
            page.on("framenavigated", lambda frame: self._frame_changed(current, frame))
            self.sessions[key] = self.selected[owner] = current
            return current
        except BaseException:
            if context:
                with suppress(Exception):
                    await context.close()
            await proxy.close()
            if temporary:
                with suppress(OSError):
                    temporary.cleanup()
            raise

    @staticmethod
    def _frame_changed(session, frame):
        if frame == session.page.main_frame:
            session.targets.clear()
            session.clear_frame()

    @staticmethod
    async def _route(route, origins):
        try:
            destination = origin(route.request.url)
        except BrowserError:
            await route.abort()
            return
        if origins is not None and destination not in origins:
            await route.abort()
        else:
            await route.continue_()

    @staticmethod
    async def _goto(session: BrowserSession, url: str):
        session.clear_frame()
        session.targets.clear()
        response = await session.page.goto(url, wait_until="domcontentloaded", timeout=12000)
        if response and response.status >= 400:
            raise BrowserError("navigation_failed")

    async def check_rendering(self) -> None:
        """Confirma que o navegador abre, renderiza e captura em um perfil temporário."""
        marker = f"check-{time.monotonic_ns()}"
        session = await self.session(marker, ("check", marker), None, lambda: None)
        try:
            await session.page.set_content("<main>Onmyōji</main>", timeout=5000)
            if await session.page.locator("main").inner_text() != "Onmyōji":
                raise BrowserError("browser_launch_failed", 503)
            image = await session.page.screenshot(type="jpeg", timeout=5000)
            if not image.startswith(b"\xff\xd8"):
                raise BrowserError("browser_launch_failed", 503)
        finally:
            await self.release_lane(marker)

    async def navigate(self, owner: str, key: tuple, portal: dict | None, url: str, check):
        session = await self.session(owner, key, portal, check)
        async with self._agent_operation(session, check):
            await self._goto(session, url)
            return {"status": "ready", "origin": public_url(session.page.url)}

    @asynccontextmanager
    async def _agent_operation(self, session: BrowserSession, check):
        async with session.lock:
            check()
            if session.private:
                raise BrowserError("authentication_in_progress", 409)
            now = time.monotonic()
            session.expire_viewers(now)
            if session.control or session.suspended:
                raise BrowserError("browser_paused", 409)
            session.last_used = now
            session.agent_working = True
            try:
                yield
            finally:
                session.agent_working = False
                session.agent_last_used = session.last_used = time.monotonic()

    async def tool(self, owner: str, action: str, arguments: dict, check):
        session = self.selected.get(owner)
        if session is None or session.page.is_closed():
            raise BrowserError("browser_not_open", 404)
        async with self._agent_operation(session, check):
            page = session.page
            if action == "inspect":
                return await self._inspect(session)
            if action == "screenshot":
                image = await self._masked_image(session, quality=58)
                return {"image": b64encode(image).decode("ascii")}
            reference = arguments.get("target")
            if not isinstance(reference, str) or reference not in session.targets:
                raise BrowserError("invalid_target")
            handle = session.targets.pop(reference)
            if not await handle.evaluate(_VISIBLE):
                raise BrowserError("invalid_target")
            if action == "click":
                await handle.click(timeout=6000)
            else:
                text = arguments["text"]
                if text and (arguments.get("sensitive") or await handle.evaluate('(e, fields) => e.matches(fields)', SENSITIVE_FIELDS)):
                    session.remember_secret(text)
                    await session.stop_cast()
                    check()
                await handle.fill(text, timeout=6000)
            session.targets.clear()
            return {"status": "ready", "origin": public_url(page.url)}

    @staticmethod
    async def _masked_image(session: BrowserSession, *, quality: int) -> bytes:
        from playwright.async_api import Error as PlaywrightError

        try:
            async with asyncio.timeout(5):
                for _ in range(2):
                    try:
                        return await BrowserRuntime._capture_masked_image(session, quality=quality)
                    except PlaywrightError:
                        # A navegação pode substituir um frame durante a montagem das máscaras.
                        if session.page.is_closed():
                            break
        except TimeoutError:
            raise BrowserError("browser_timeout", 503) from None
        raise BrowserError("browser_capture_failed", 503)

    @staticmethod
    async def _capture_masked_image(session: BrowserSession, *, quality: int) -> bytes:
        masks = []
        for frame in session.page.frames:
            masks.append(frame.locator(SENSITIVE_FIELDS))
            if session.redact:
                fields = frame.locator(_EDITABLE)
                hidden = await fields.evaluate_all(
                    '(elements, values) => elements.flatMap((e, i) => values.includes(e.value ?? e.innerText) ? [i] : [])',
                    session.redact,
                )
                masks.extend(fields.nth(index) for index in hidden)
                masks.extend(frame.get_by_text(value, exact=len(value) < 4) for value in session.redact)
        return await session.page.screenshot(type="jpeg", quality=quality, mask=masks, timeout=5000)

    async def _inspect(self, session: BrowserSession) -> dict:
        page = session.page
        handles = await page.locator(_ELEMENTS).element_handles()
        session.targets = {}
        elements = []
        for handle in handles[:160]:
            item = await handle.evaluate(_TARGET)
            if item is None:
                continue
            reference = f"e{len(elements) + 1}"
            session.targets[reference] = handle
            elements.append({"target": reference, **item, "label": _redact(item["label"], session.redact)})
            if len(elements) >= 90:
                break
        text = await page.locator("body").evaluate('e => e.innerText.slice(0, 20000)', timeout=5000)
        return {"origin": public_url(page.url), "text": _redact(text, session.redact), "elements": elements}

    @staticmethod
    async def _locate(page, target: dict):
        frame = page.main_frame
        for selector in target["frame"]:
            locator = frame.locator(selector)
            if await locator.count() != 1:
                raise BrowserError("login_field_missing")
            handle = await locator.element_handle(timeout=2500)
            frame = await handle.content_frame() if handle is not None else None
            if frame is None:
                raise BrowserError("login_field_missing")
        locator = frame.locator(target["selector"])
        if await locator.count() != 1:
            raise BrowserError("login_field_missing")
        handle = await locator.element_handle(timeout=2500)
        if handle is None or not await handle.is_visible():
            raise BrowserError("login_field_missing")
        return frame, handle

    async def _success(self, page, portal: dict, wait: float) -> bool:
        until = time.monotonic() + wait
        while True:
            try:
                frame, _ = await self._locate(page, portal["success"]["target"])
                if origin(frame.url, secure=True) == portal["success"]["origin"] and origin(page.url, secure=True) in portal["origins"]:
                    return True
            except Exception:
                pass
            if time.monotonic() >= until:
                return False
            await asyncio.sleep(0.20)

    async def _step(self, page, portal: dict, step: dict):
        until = time.monotonic() + 9
        while True:
            try:
                button_frame, submit = await self._locate(page, step["submit"])
                self._check_origin(page, button_frame, step, portal)
                fields = {}
                for field, selector in step["fields"].items():
                    frame, handle = await self._locate(page, selector)
                    if frame != button_frame:
                        raise BrowserError("login_destination_denied")
                    await self._check_field(handle, submit, field, step)
                    fields[field] = handle
                return button_frame, submit, fields
            except BrowserError as error:
                if error.code != "login_field_missing" or time.monotonic() >= until:
                    raise
                await asyncio.sleep(0.25)

    @staticmethod
    def _check_origin(page, frame, step: dict, portal: dict):
        if origin(page.url, secure=True) not in portal["origins"] or origin(frame.url, secure=True) != step["origin"]:
            raise BrowserError("login_destination_denied")

    @staticmethod
    async def _check_field(handle, button, field: str, step: dict):
        actual = await handle.evaluate(_FORM_DATA, button)
        types = {"password": {"password"}, "username": {"text", "email", "tel", "number"},
                 "totp": {"text", "tel", "number", "password"}}
        if (origin(actual["url"], secure=True) != step["origin"] or not actual["same"]
                or origin(actual["action"], secure=True) != step["destination"]
                or actual["native"] and actual["method"] != "post"
                or actual["tag"] != "input" or actual["type"] not in types[field]
                or actual["disabled"] or actual["readonly"]):
            raise BrowserError("login_destination_denied")

    async def prepare_login(self, owner: str, key: tuple, portal: dict, check) -> bool:
        session = await self.session(owner, key, portal, check)
        async with self._agent_operation(session, check):
            if await self._success(session.page, portal, 0):
                return True
            await self._goto(session, portal["url"])
            return await self._success(session.page, portal, 0)

    async def login(self, owner: str, key: tuple, portal: dict, check):
        session = await self.session(owner, key, portal, check)
        async with self._agent_operation(session, check):
            session.private = True
            await session.stop_cast()
            result = {"status": "intervention_required", "reason": "login_unconfirmed"}
            try:
                if await self._success(session.page, portal, 0):
                    result = {"status": "authenticated"}
                else:
                    await self._goto(session, portal["url"])
                    if await self._success(session.page, portal, 0):
                        result = {"status": "authenticated"}
                    else:
                        result = await self._fill_login(session, portal, check)
                return result
            except CredentialError:
                return {"status": "intervention_required", "reason": "credential_unavailable"}
            except BrowserError as error:
                return {"status": "intervention_required", "reason": error.code}
            except Exception:
                return {"status": "intervention_required", "reason": "login_unconfirmed"}
            finally:
                await self._sanitize_login(session, portal, result)

    async def _fill_login(self, session: BrowserSession, portal: dict, check):
        page = session.page
        filled = []
        for step in portal["steps"]:
            frame, button, handles = await self._step(page, portal, step)
            for field, handle in handles.items():
                check()
                reference = (portal["totp"] or portal["login"]) if field == "totp" else portal["login"]
                secret = await asyncio.to_thread(live_value, self.root, reference, field)
                if field == "totp":
                    remaining = secret["expiresAt"] - time.time()
                    if remaining < 5:
                        await asyncio.sleep(max(0, remaining) + 0.1)
                        secret = await asyncio.to_thread(live_value, self.root, reference, field)
                        if secret["expiresAt"] - time.time() < 5:
                            raise BrowserError("totp_expiring")
                check()
                self._check_origin(page, frame, step, portal)
                await self._check_field(handle, button, field, step)
                session.remember_secret(secret["value"])
                await handle.fill(secret["value"], timeout=3000)
                filled.append(handle)
            check()
            self._check_origin(page, frame, step, portal)
            for field, handle in handles.items():
                await self._check_field(handle, button, field, step)
            await button.click(timeout=5000)
        if not await self._success(page, portal, 9):
            return {"status": "intervention_required", "reason": "login_unconfirmed"}
        for handle in filled:
            with suppress(Exception):
                await handle.evaluate("e => { if (e.isConnected) e.value = ''; }")
        return {"status": "authenticated"}

    async def _sanitize_login(self, session: BrowserSession, portal: dict, result: dict):
        try:
            if result["status"] != "authenticated":
                await session.page.goto("about:blank", timeout=3000)
                await self._goto(session, portal["url"])
        except (Exception, asyncio.CancelledError):
            with suppress(Exception):
                await session.page.close()
        finally:
            session.private = False
            session.last_used = time.monotonic()
            session.clear_frame()

    async def user_activity(self, owner: str) -> str:
        session = self.selected.get(owner)
        if session is None or session.page.is_closed():
            return "idle"
        return session.activity(time.monotonic())

    async def viewer(self, owner: str, action: str, payload: dict, check):
        session = self.selected.get(owner)
        if session is None or session.page.is_closed():
            return {"status": "browser_not_open", "activity": "idle"}
        check()
        if session.private and action != "close":
            return {"status": "authentication_in_progress", "activity": "active"}
        if action == "frame" and session.lock.locked():
            return {"status": "busy", "activity": session.activity(time.monotonic())}
        async with session.lock:
            check()
            if session.private and action != "close":
                return {"status": "authentication_in_progress", "activity": "active"}
            return await self._view_operation(session, action, payload, check)

    async def _view_operation(self, session, action: str, payload: dict, check) -> dict:
        identifier = payload["viewer"]
        if action == "close":
            session.viewers.pop(identifier, None)
            if session.control == identifier:
                session.clear_control()
            if not session.viewers:
                await session.stop_cast()
            return {"status": "closed"}
        now = time.monotonic()
        session.expire_viewers(now)
        session.viewers[identifier] = now + VIEWER_LEASE_SECONDS
        session.last_used = now
        controlling = session.control == identifier
        details = {}
        if action in ("take", "release"):
            if session.control not in (None, identifier):
                raise BrowserError("viewer_busy", 409)
            if action == "take":
                session.control = identifier
                session.suspended = True
            else:
                session.clear_control()
        elif action in ("input", "pick", "navigate", "find"):
            if not controlling:
                raise BrowserError("viewer_not_controlling", 409)
            session.targets.clear()
            if action == "pick":
                return await self._pick(session, payload)
            if action == "input":
                await self._input(session, payload)
            else:
                try:
                    navigation = await self._navigation(session)
                    if action == "navigate":
                        await navigation.navigate(payload, session.proxy.origins, check)
                    else:
                        details["find"] = await navigation.find(payload)
                except BrowserError:
                    raise
                except Exception:
                    code = "find_unavailable" if action == "find" else "navigation_failed"
                    raise BrowserError(code, 503) from None
        elif session.redact:
            # A transmissão contínua do Chrome não oferece máscaras de DOM.
            image = await self._masked_image(session, quality=55)
            session.latest = b64encode(image).decode("ascii") if len(image) <= 512 * 1024 else None
            session.sequence += 1
        elif not session.casting:
            generation = session.cast_generation

            async def frame(data):
                if (generation == session.cast_generation and not session.private
                        and len(data["data"]) <= 512 * 1024):
                    session.latest = b64encode(data["data"]).decode("ascii")
                    session.sequence += 1

            session.casting = True
            try:
                await session.page.screencast.start(on_frame=frame, quality=55, size=VIEWPORT)
            except asyncio.CancelledError:
                await session.stop_cast()
                raise
            except Exception:
                await session.stop_cast()
                raise BrowserError("browser_capture_failed", 503) from None
        controlling = session.control == identifier
        if payload.get("navigation") or action == "navigate":
            try:
                navigation = await self._navigation(session)
                details["navigation"] = await navigation.snapshot(session.proxy.origins, session.redact, history=controlling)
            except Exception:
                details["navigation"] = {"error": "navigation_unavailable"}
        return {"status": "paused" if session.suspended else "ready", "controlling": controlling,
                "control_taken": session.control is not None, "activity": session.activity(now),
                "sequence": session.sequence, "origin": public_url(session.page.url),
                "frame": session.latest if action == "frame" and payload.get("after") != session.sequence else None,
                **details}

    @staticmethod
    async def _navigation(session):
        if session.navigation is None:
            session.navigation = await BrowserNavigation.open(session.page)
        return session.navigation

    @staticmethod
    async def _input(session, payload):
        page = session.page
        kind = payload.get("kind")
        if kind == "click":
            await page.mouse.click(payload["x"] * VIEWPORT["width"], payload["y"] * VIEWPORT["height"])
        elif kind == "wheel":
            if "x" in payload:
                await page.mouse.move(payload["x"] * VIEWPORT["width"], payload["y"] * VIEWPORT["height"])
            await page.mouse.wheel(payload["dx"], payload["dy"])
        elif kind == "key":
            await page.keyboard.press(payload["key"])
        elif kind == "text":
            await page.keyboard.insert_text(payload["text"])

    async def _pick(self, session, payload):
        frame, chain = session.page.main_frame, []
        x, y = payload["x"] * VIEWPORT["width"], payload["y"] * VIEWPORT["height"]
        for _ in range(6):
            hit = await frame.evaluate(_PICK, [x, y])
            if not hit:
                break
            if hit["tag"] != "iframe":
                return {"status": "selected", "origin": origin(frame.url, secure=True),
                        "destination": public_url(hit["action"]),
                        "target": {"frame": chain, "selector": hit["selector"]}}
            handle = await frame.locator(hit["selector"]).element_handle(timeout=2500)
            frame = await handle.content_frame() if handle is not None else None
            if frame is None:
                break
            x, y = x - hit["left"], y - hit["top"]
            chain.append(hit["selector"])
        raise BrowserError("invalid_target")

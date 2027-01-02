"""Entradas públicas e recursos Android gerados a partir da Skin salva."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from PIL import Image, ImageOps
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog
from onmyoji_daemon.public_hosts.cloudflare import read_tunnel_inventory
from onmyoji_daemon.public_hosts.oauth import CallbackHosts
from onmyoji_daemon.public_hosts.origin import https_origin
from onmyoji_daemon.public_hosts.validation import HostValidation
from onmyoji_daemon.web_panel_hosts import read_panel_hosts

ICON = "webui/public/assets/pwa-icon-512.png"
COLORS = ("background", "primary", "text", "muted")
IMAGES = ("icon", "logo", "splash")


def hosts(root: Path) -> tuple[dict, str]:
    catalog = PublicHostCatalog(root)
    state = catalog.read()
    inventory = read_tunnel_inventory(root)
    options = CallbackHosts(state, inventory).options
    registered = {item["origin"] for item in state["hosts"].values()}
    reserved = {item.hostname for item in inventory.routes} if inventory else set()
    legacy, selected = read_panel_hosts(root)
    for origin in legacy:
        if origin not in registered and urlsplit(origin).hostname not in reserved:
            alias = "android-" + hashlib.sha256(origin.encode()).hexdigest()[:16]
            options[origin] = dict(origin=origin, alias=alias, access={"type": "direct"},
                                   revision=state["revision"], state="configured")
    preferred = catalog.resolve("web-ui", "android")
    if preferred["state"] != "unbound":
        selected = preferred.get("origin", "")
    elif not selected and len(options) == 1:
        selected = next(iter(options))
    return options, selected if selected in options else ""


def require_host(root: Path, origin: str) -> dict:
    host = hosts(root)[0].get(origin)
    if not host or not re.fullmatch(r"https://[a-z0-9.\[\]:-]+", origin) or https_origin(origin) != origin:
        raise ValueError("Escolha um endereço HTTPS cadastrado para o painel.")
    return host


def validation_for(root: Path, origin: str):
    host = require_host(root, origin)
    def inspect(alias):
        current = require_host(root, origin)
        if current["alias"] != alias:
            raise ValueError("O endereço do painel mudou durante a validação.")
        return current

    return host, HostValidation(PublicHostCatalog(root), inspect_host=inspect)


def verify_host(root: Path, origin: str) -> None:
    host, validation = validation_for(root, origin)

    def valid(item):
        return (item.get("service") == "web-ui" and item.get("origin") == origin
                and item.get("scope") in ("server_public_address", "external_browser")
                and item.get("code") == "verified")
    if not any(map(valid, validation.evidence(host))) and not valid(
            validation.probe(host["alias"], "web-ui", host["revision"])):
        raise ValueError("Valide o endereço HTTPS em um navegador externo e tente novamente.")


def skin_files(root: Path, skin: dict) -> tuple[dict, dict]:
    name = skin["name"].strip()
    if not 1 <= len(name) <= 100 or re.search(r"[\x00-\x1f\x7f]", name):
        raise ValueError("Revise o nome da Skin.")
    palette = {key: skin[key].upper() for key in COLORS}
    palette["splash_background"] = skin.get("splashBackground", skin["background"]).upper()
    palette["icon_background"] = skin.get("iconBackground", skin["background"]).upper()
    palette["bar"] = skin.get("bar", skin["background"]).upper()
    if not all(re.fullmatch("#[0-9A-F]{6}", c) for c in palette.values()):
        raise ValueError("Revise as cores da Skin.")
    images = {}
    for key in IMAGES:
        value = skin.get(key)
        if value:
            if not re.fullmatch(r"configs/web-ui/logos/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.png", value):
                raise ValueError("Use um PNG da Skin salva.")
            path = root / value
            if path.resolve() != path or not path.is_file() or path.stat().st_size > 12 * 1024**2:
                raise ValueError("Imagem da Skin indisponível ou muito grande.")
            images[key] = path
    images.setdefault("icon", images.get("logo", root / ICON))
    images.setdefault("logo", images["icon"])
    images.setdefault("splash", images["logo"])
    return {"name": name, **palette}, images


def fingerprint(root: Path, origin: str, skin: dict) -> str:
    theme, images = skin_files(root, skin)
    h = hashlib.sha256(json.dumps([origin, theme], sort_keys=True).encode())
    for key, path in sorted(images.items()):
        h.update(key.encode() + hashlib.sha256(path.read_bytes()).digest())
    app = root / "android-app"
    for path in [*sources(app), app / "instance_brand.py", app / "instance_build.py"]:
        h.update(path.relative_to(app).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def sources(app: Path):
    for name in ("build.gradle.kts", "settings.gradle.kts", "gradle.properties", "build.py"):
        if (app / name).is_file():
            yield app / name
    for variant in ("main", "debug", "instance"):
        for path in sorted((app / "src" / variant).rglob("*")):
            if path.is_file() and path.suffix in {".kt", ".xml", ".png", ".java"}:
                if path.resolve() != path:
                    raise ValueError("Fonte Android fora da árvore de compilação.")
                yield path


def _png(path: Path, size: int) -> Image.Image:
    with Image.open(path, formats=["PNG"]) as source:
        if max(source.size) > 2048:
            raise ValueError("Use imagens de até 2048 pixels na Skin.")
        image = source.convert("RGBA")
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        result = Image.new("RGBA", (size, size))
        result.alpha_composite(image, ((size-image.width)//2, (size-image.height)//2))
        return result


def generate(root: Path, skin: dict, res: Path) -> None:
    theme, images = skin_files(root, skin)

    def light(color):
        rgb = (int(color[i:i+2], 16) / 255 for i in (1, 3, 5))
        linear = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb)
        return sum(v * weight for v, weight in zip(linear, (0.2126, 0.7152, 0.0722))) > 0.179

    theme["button_text"] = "#000000" if light(theme["primary"]) else "#FFFFFF"
    theme["field_background"] = theme["background"]
    theme["error_text"] = theme["text"]

    def resource(name):
        path = res / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    name = escape(theme["name"].replace("\\", "\\\\").replace('"', '\\"'))
    colors = "".join(f'<color name="panel_{key}">{value}</color>\n'
                     for key, value in theme.items() if key != "name")
    resource("values/brand.xml").write_text(f"""<resources>
    <string name="panel_brand" formatted="false">"{name}"</string>
    <string name="panel_description">Painel indisponível</string>
    <string name="panel_help">Este aplicativo se conecta ao endereço acima. Se ele mudou, baixe a atualização pelo novo painel.</string>
    {colors}
    <color name="voice_action">@color/panel_primary</color>
    <color name="voice_surface">@color/panel_muted</color>
    <style name="PanelTheme" parent="@android:style/Theme.Material.NoActionBar">
        <item name="android:windowBackground">@drawable/brand_start</item>
        <item name="android:statusBarColor">@color/panel_bar</item>
        <item name="android:colorAccent">@color/panel_primary</item>
    </style>
</resources>""", encoding="utf-8")
    resource("values-v31/start.xml").write_text("""<resources>
    <style name="PanelTheme" parent="@android:style/Theme.Material.NoActionBar">
        <item name="android:windowBackground">@color/panel_background</item>
        <item name="android:colorAccent">@color/panel_primary</item>
        <item name="android:statusBarColor">@color/panel_bar</item>
        <item name="android:windowSplashScreenBackground">@color/panel_splash_background</item>
        <item name="android:windowSplashScreenAnimatedIcon">@drawable/brand_splash</item>
    </style>
</resources>""", encoding="utf-8")
    resource("drawable/brand_start.xml").write_text("""<layer-list xmlns:android="http://schemas.android.com/apk/res/android">
    <item android:drawable="@color/panel_splash_background"/>
    <item android:gravity="center" android:width="160dp" android:height="160dp" android:drawable="@drawable/brand_splash"/>
</layer-list>""", encoding="utf-8")
    for directory, mono in (("mipmap", ""), ("mipmap-v33", '<monochrome android:drawable="@drawable/ic_radio"/>')):
        resource(directory + "/ic_launcher.xml").write_text(f"""<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@color/panel_icon_background"/>
    <foreground><inset android:drawable="@drawable/brand_icon" android:inset="18%"/></foreground>
    {mono}
</adaptive-icon>""", encoding="utf-8")
    icon = _png(images["icon"], 512)
    icon.save(resource("drawable-nodpi/brand_icon.png"))
    _png(images["logo"], 512).save(resource("drawable-nodpi/onmyoji_seal.png"))
    splash = Image.new("RGBA", (768, 768))
    splash.alpha_composite(_png(images["splash"], 512), (128, 128))
    splash.save(resource("drawable-nodpi/brand_splash.png"))
    small = icon.resize((96, 96), Image.Resampling.LANCZOS)
    mask = small.getchannel("A")
    if mask.histogram()[255] > 0.90 * 96**2:
        mask = ImageOps.autocontrast(ImageOps.grayscale(small))
        if mask.getpixel((0, 0)) > 128:
            mask = ImageOps.invert(mask)
    if mask.getbbox():
        glyph = Image.new("RGBA", small.size, "white")
        glyph.putalpha(mask)
        glyph.save(resource("drawable/ic_radio.png"))

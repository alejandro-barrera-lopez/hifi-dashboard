"""Exercise the built demo with Chromium and capture responsive layouts."""

import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

PHONES = ((360, 800), (390, 844), (412, 915), (430, 932))


def no_horizontal_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def check_phone(page, width: int, height: int):
    expect(page.locator(".track-title")).to_be_visible()
    expect(page.get_by_role("button", name="Ruta de señal", exact=False)).to_have_attribute("aria-expanded", "false")
    expect(page.get_by_role("slider", name="Volumen de la fuente")).to_be_hidden()
    no_horizontal_overflow(page)
    nav = page.get_by_role("navigation", name="Menú principal")
    nav_y = nav.bounding_box()["y"]
    assert page.locator(".sidebar").evaluate("(el) => getComputedStyle(el).position") == "fixed"
    for target in (
        page.locator(".artwork"),
        page.get_by_role("button", name="Pista anterior"),
        page.get_by_role("button", name="Pausar", exact=True),
        page.get_by_role("button", name="Pista siguiente"),
        page.get_by_role("slider", name="Volumen principal"),
        nav.get_by_role("link", name="Inicio"),
        *page.locator(".source-card").all(),
    ):
        rect = target.bounding_box()
        assert rect["width"] >= 44 and rect["height"] >= 44, target
        if target.get_attribute("href") != "#/inicio":
            assert rect["y"] + rect["height"] <= nav_y, f"Control covered at {width}×{height}: {target}"
    assert page.locator(".source-card").evaluate_all(
        "(cards) => cards.every(card => card.offsetTop === cards[0].offsetTop)"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3100")
    parser.add_argument("--output", type=Path, default=Path("/tmp/hifi-screenshots"))
    parser.add_argument("--chromium", help="Path to a system Chromium binary")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chromium)
        for width, height in (*PHONES, *((h, w) for w, h in PHONES)):
            context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=True, has_touch=True, reduced_motion="reduce")
            page = context.new_page()
            page.goto(args.url)
            check_phone(page, width, height)
            page.screenshot(path=args.output / f"mobile-{width}x{height}.png")
            context.close()

        for width, height in ((1024, 800), (1440, 1000)):
            desktop = browser.new_page(viewport={"width": width, "height": height}, reduced_motion="reduce")
            desktop.goto(args.url)
            expect(desktop.get_by_role("heading", name="Ruta de señal")).to_be_visible()
            expect(desktop.locator(".path-stages")).to_be_visible()
            no_horizontal_overflow(desktop)
            desktop.screenshot(path=args.output / f"desktop-{width}x{height}.png", full_page=True)
            desktop.close()

        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page = context.new_page()
        page.goto(args.url)
        page.get_by_role("button", name="Pausar", exact=True).tap()
        expect(page.get_by_role("button", name="Reproducir", exact=True)).to_be_enabled()
        page.get_by_role("button", name="Pista siguiente").tap()
        expect(page.locator(".track-title")).to_have_text("Blue Hour")
        page.get_by_role("button", name="Reproducir", exact=True).tap()
        expect(page.get_by_role("button", name="Pausar", exact=True)).to_be_enabled()
        page.get_by_role("button", name="Silenciar", exact=True).tap()
        expect(page.get_by_role("button", name="Restaurar sonido", exact=True)).to_be_enabled()
        page.get_by_role("button", name="Restaurar sonido", exact=True).tap()
        page.get_by_role("button", name="Controles de la fuente").tap()
        expect(page.get_by_role("slider", name="Volumen de la fuente")).to_be_visible()
        page.get_by_role("button", name="Reproducción aleatoria").tap()
        expect(page.get_by_role("button", name="Reproducción aleatoria")).to_have_attribute("aria-pressed", "true")
        page.get_by_role("button", name="Repetición desactivada").tap()
        expect(page.get_by_role("button", name="Repetir cola")).to_be_visible()

        page.get_by_role("button", name="Ampliar carátula y datos de la pista").tap()
        expect(page.get_by_role("dialog")).to_be_visible()
        page.get_by_role("button", name="Cerrar", exact=True).tap()
        expect(page.get_by_role("dialog")).to_be_hidden()
        page.get_by_role("button", name="Ruta de señal", exact=False).tap()
        expect(page.locator(".path-stages")).to_be_visible()
        page.get_by_role("link", name="Emparejamiento de invitados", exact=True).tap()
        page.get_by_role("button", name="Emparejar dispositivo").tap()
        expect(page.get_by_role("timer")).to_be_visible()
        page.get_by_role("button", name="Simular confirmación").tap()
        expect(page.get_by_role("heading", name="Confirma el emparejamiento")).to_be_visible()
        page.get_by_role("button", name="Confirmar", exact=True).tap()
        expect(page.get_by_role("heading", name="Invitado 1")).to_be_visible()
        page.get_by_role("link", name="Ajustes", exact=True).tap()
        expect(page.get_by_text("0.3.0", exact=True)).to_be_visible()
        page.get_by_role("button", name="Mezcla libre", exact=False).tap()
        page.get_by_role("link", name="Dispositivos", exact=True).tap()
        for name in ("Nothing Phone (2a) Plus", "Invitado 1"):
            page.get_by_role("button", name=f"Simular audio {name}", exact=True).tap()
            expect(page.get_by_role("button", name=f"Detener audio simulado {name}", exact=True)).to_be_visible()
        no_horizontal_overflow(page)
        page.screenshot(path=args.output / "mobile-bluetooth-devices.png", full_page=True,
                        style=".skip-link { visibility: hidden }")
        page.get_by_role("link", name="Inicio", exact=True).tap()
        page.locator(".mixer-summary").tap()
        mixer = page.locator(".mixer")
        for name in ("Nothing Phone (2a) Plus", "Invitado 1"):
            expect(mixer.get_by_role("slider", name=f"Volumen de {name}", exact=True)).to_be_enabled()
        mixer.get_by_role("button", name="Silenciar Invitado 1", exact=True).tap()
        expect(mixer.get_by_role("button", name="Restaurar sonido de Invitado 1", exact=True)).to_be_enabled()
        expect(mixer.get_by_role("button", name="Silenciar Nothing Phone (2a) Plus", exact=True)).to_be_enabled()
        no_horizontal_overflow(page)
        mixer.screenshot(path=args.output / "mobile-mixer.png")

        mixed = browser.new_page(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
        mixed.goto(args.url)
        mixed.locator(".mixer-summary").click()
        expect(mixed.get_by_role("slider", name="Volumen de Invitado 1", exact=True)).to_be_visible()
        no_horizontal_overflow(mixed)
        mixed.screenshot(path=args.output / "desktop-mixer.png", full_page=True)
        mixed.close()

        page.wait_for_function("navigator.serviceWorker.controller !== null")
        manifest = page.request.get(args.url + "/manifest.webmanifest").json()
        assert manifest["display"] == "standalone"
        assert {icon["sizes"] for icon in manifest["icons"]} >= {"192x192", "512x512"}
        for icon in manifest["icons"]:
            assert page.request.get(args.url + icon["src"]).ok
        context.set_offline(True)
        assert page.evaluate("fetch('/api/v1/state').then(() => false, () => true)")
        page.reload()
        expect(page.get_by_role("heading", name="Sin conexión")).to_be_visible()
        assert page.evaluate("caches.keys().then(keys => keys.length)") == 0
        context.set_offline(False)
        page.get_by_role("link", name="Volver a intentar").click()
        expect(page.locator(".track-title")).to_be_visible()
        context.close()

        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, service_workers="block")
        page = context.new_page()
        state = page.request.get(args.url + "/api/v1/state").json()
        track = next(source["track"] for source in state["sources"] if source["id"] == "spotify")
        track["title"] = "Una pista con un título deliberadamente largo para comprobar cómo se adapta la interfaz"
        track["artists"] = ["UnlabeledBandWithAVeryLongUnbrokenNameWithoutSpaces" * 2]
        page.route("**/api/v1/state", lambda route: route.fulfill(json=state))
        page.route("**/api/v1/events", lambda route: route.abort())
        page.goto(args.url)
        expect(page.locator(".track-title")).to_have_text(track["title"])
        no_horizontal_overflow(page)
        expect(page.get_by_role("slider", name="Volumen principal")).to_be_in_viewport()
        page.screenshot(path=args.output / "mobile-long-metadata.png")
        context.close()
    print("Verified 8 phone layouts, 2 desktop layouts, playback, pairing confirmation, two Bluetooth inputs, mixer isolation and PWA behavior.")


if __name__ == "__main__":
    main()

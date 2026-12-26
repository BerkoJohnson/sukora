"""Every htmx event our own templates and scripts listen for must exist in the bundled htmx.

The pilot found three listeners wired to htmx 1.x camelCase names
(``htmx:sendError``, ``htmx:responseError``, ``htmx:configRequest``) that the
bundled build never emits, so offline attendance replay and failure toasts were
silently dead. These tests read the emitted names out of the shipped bundle
instead of hard-coding them, so the contract is re-checked whenever htmx is
upgraded.
"""

import re
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE = REPO_ROOT / "static" / "js" / "htmx.min.js"
LISTENER_FILES = [
    REPO_ROOT / "static" / "js" / "roll_call_offline.js",
    REPO_ROOT / "templates" / "components" / "toasts.html",
    REPO_ROOT / "templates" / "base.html",
]

# Keys htmx 1.x put on event.detail and the bundled build replaced with `ctx`.
LEGACY_DETAIL_KEYS = ["requestConfig", "configRequest", "responseError", "sendError"]

EVENT_NAME = re.compile(r"""["'](htmx:[A-Za-z0-9_:.-]+)["']""")


def emitted_event_names():
    return set(re.findall(r"htmx:[A-Za-z0-9_:.-]+", BUNDLE.read_text(encoding="utf-8")))


class HtmxEventContractTests(SimpleTestCase):
    def test_bundle_emits_the_events_our_code_listens_for(self):
        emitted = emitted_event_names()
        self.assertIn("htmx:error", emitted, "the shipped htmx build changed shape")

        for path in LISTENER_FILES:
            with self.subTest(source=path.name):
                referenced = set(EVENT_NAME.findall(path.read_text(encoding="utf-8")))
                self.assertTrue(referenced, f"{path.name} references no htmx events")
                self.assertEqual(
                    sorted(referenced - emitted),
                    [],
                    f"{path.name} listens for events the bundled htmx never emits",
                )

    def test_no_legacy_htmx_names_or_detail_keys_remain(self):
        for path in LISTENER_FILES:
            source = path.read_text(encoding="utf-8")
            for legacy in LEGACY_DETAIL_KEYS:
                with self.subTest(source=path.name, legacy=legacy):
                    self.assertNotIn(legacy, source)

    def test_listeners_read_the_bundled_detail_shape(self):
        # The bundled build hands listeners one request context on
        # ``detail.ctx``; htmx 1.x flattened it onto ``detail`` directly.
        ctx_usage = re.compile(r"detail\??\.ctx")
        for path in LISTENER_FILES:
            with self.subTest(source=path.name):
                self.assertRegex(
                    path.read_text(encoding="utf-8"),
                    ctx_usage,
                    f"{path.name} does not read the bundled detail.ctx payload",
                )

    def test_bundle_still_exposes_the_trigger_header_the_toasts_read(self):
        # toasts.html stays quiet when ``ctx.hx.trigger`` carries a showToast.
        bundle = BUNDLE.read_text(encoding="utf-8")
        self.assertRegex(bundle, r"\.hx\?*\.?\.trigger")
        toasts = (REPO_ROOT / "templates" / "components" / "toasts.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("ctx?.hx?.trigger", toasts)

"""Static consistency checks for the single-file frontend.

`index.html` is one 7,000-line file, and the two failure modes that quietly
break it are (a) JS that reaches for an element id that no longer exists — the
handler then does nothing and the button looks dead — and (b) an inline
`onclick="fn(...)"` naming a function that was renamed or deleted. Both are
invisible to the Python tests, so check them here instead.
"""

import json
import re
import unittest
from pathlib import Path


INDEX = Path(__file__).resolve().parents[1] / "index.html"

# getElementById('page-' + t) builds its id at runtime; only a literal with
# nothing after the quote is a real, statically checkable reference.
STATIC_ID_LOOKUP = re.compile(r"""getElementById\(\s*(['"])([\w-]+)\1\s*\)""")
MARKUP_ID = re.compile(r'\bid="([\w-]+)"')
INLINE_HANDLER = re.compile(
    r'''\bon(?:click|change|input|keydown|keyup|submit|focus|blur|paste|wheel|dblclick)\s*=\s*"([^"]*)"''',
    re.IGNORECASE,
)
FUNCTION_DEF = re.compile(r"""function\s+([A-Za-z_$][\w$]*)\s*\(""")
# Provided by the browser, or by the Tauri bridge, not by this file.
BROWSER_GLOBALS = {
    "alert", "confirm", "prompt", "event", "if", "return", "typeof", "new",
    "function", "void", "delete", "in", "of", "instanceof", "await", "do",
    "else", "switch", "catch", "throw", "case", "encodeURIComponent",
    "decodeURIComponent", "parseInt", "parseFloat", "isNaN", "JSON", "Math",
    "Date", "String", "Number", "Boolean", "Array", "Object", "Set", "Map",
    "fetch", "setTimeout", "setInterval", "clearTimeout", "clearInterval",
}


def markup_without_scripts(html):
    return re.sub(r"<script\b.*?</script>", "", html, flags=re.DOTALL | re.IGNORECASE)


def without_css_comments(css):
    """CSS minus its `/* */` prose.

    Explanatory comments in this sheet quote the very declarations they justify, so
    a test that greps the raw text passes on the comment while the actual rule has
    been changed — which is how a guard for `overflow: hidden` stopped guarding.
    """
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def text_the_user_can_read(html):
    """Markup with `<script>` and `<style>` removed — what is actually on screen.

    A glyph in a CSS comment is documentation; the same glyph in a sentence under
    a switch is a promise about a control that may not exist.
    """
    out = re.sub(r"<style\b.*?</style>", "", markup_without_scripts(html),
                 flags=re.DOTALL | re.IGNORECASE)
    return re.sub(r"<!--.*?-->", "", out, flags=re.DOTALL)


class FrontendConsistencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        cls.markup = markup_without_scripts(cls.html)
        cls.ids = set(MARKUP_ID.findall(cls.markup))
        cls.css = "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style>", cls.html,
                                        re.DOTALL | re.IGNORECASE))

    def test_every_static_element_id_lookup_exists(self):
        missing = sorted(
            ref for ref in STATIC_ID_LOOKUP.findall(self.html)
            if ref[1] not in self.ids
        )
        self.assertEqual(
            missing, [],
            "getElementById() targets that no element defines: "
            + ", ".join(ref[1] for ref in missing),
        )

    def test_inline_handlers_reference_defined_functions(self):
        defined = set(FUNCTION_DEF.findall(self.html))
        undefined = set()
        for body in INLINE_HANDLER.findall(self.html):
            # Drop string literals ('Best (Max Quality)' is a value, not a call)
            # and only look at bare identifiers — never `foo.bar(`, which is a
            # method on an object rather than a page function.
            body = re.sub(r"'[^']*'", "''", body)
            for name in re.findall(r"(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(", body):
                if name not in defined and name not in BROWSER_GLOBALS:
                    undefined.add(name)
        self.assertEqual(
            undefined, set(),
            f"inline handlers call functions that are never defined: {sorted(undefined)}",
        )

    def test_ids_are_unique_in_the_markup(self):
        ids = MARKUP_ID.findall(self.markup)
        duplicated = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(duplicated, [], f"duplicate id attributes: {duplicated}")

    def has_tag_with(self, tag, *attributes):
        """True when some <tag> carries all of these attributes, whatever order
        or line breaks the markup uses."""
        for open_tag in re.findall(r"<" + tag + r"\b[^>]*>", self.markup, re.DOTALL):
            if all(attr in open_tag for attr in attributes):
                return True
        return False

    def test_tab_strips_are_real_tablists(self):
        """The animated tabs depend on this structure staying intact."""
        for strip_id, tab_id, panel_id in (
            ("topnav", 'id="tab-dl"', 'id="page-dl"'),
            ("hist-tabs", 'id="htab-files"', 'id="hist-list"'),
        ):
            with self.subTest(strip=strip_id):
                self.assertTrue(f'id="{strip_id}"' in self.markup, f"missing #{strip_id}")
                self.assertTrue(
                    self.has_tag_with("button", tab_id, 'role="tab"'),
                    f"{tab_id} is not a role=tab button",
                )
                self.assertTrue(panel_id in self.markup, f"missing {panel_id}")
        for indicator in ("tab-indicator", "hist-indicator", "topnav-hover", "hist-hover"):
            self.assertTrue(f'id="{indicator}"' in self.markup, f"{indicator} is missing")
        # Each sliding indicator is absolutely positioned against its strip, so
        # the strip has to stay the positioning parent or the pill flies off.
        for strip in ("topnav", "hist-tabs"):
            blocks = re.findall(r"\." + re.escape(strip) + r"\s*\{[^}]*\}", self.html, re.DOTALL)
            self.assertTrue(
                any("position: relative" in block for block in blocks),
                f".{strip} is not a positioning parent for its indicator",
            )

    def test_every_icon_reference_resolves(self):
        """A `<use href="#i-…">` into a missing symbol renders *nothing*, in silence.

        That is the worst possible failure for an icon system: the button keeps its
        padding and its label and looks intentional. So every name that can reach
        the sprite has to have a symbol behind it.
        """
        symbols = set(re.findall(r'<symbol id="(i-[\w-]+)"', self.html))
        self.assertTrue(symbols, "the icon sprite disappeared")

        refs = set()
        # literal markup, and the two helper call shapes
        refs |= set(re.findall(r'<use href="#i-([\w-]+)"', self.html))
        refs |= set(re.findall(r"\bicon\(\s*['\"]([\w-]+)['\"]", self.html))
        # SITES[].icon feeds siteIcon(), which builds `#i-<name>`
        refs |= set(re.findall(r"\bicon:\s*['\"]([\w-]+)['\"]", self.html))
        # the toast/notification kind tables map a kind to an icon name; read only
        # their bodies, or every `key: 'value'` in the file looks like an icon
        for table in ("TOAST_KIND", "NOTIF_META"):
            body = re.search(r"const " + table + r" = \{(.*?)\};", self.html, re.S)
            self.assertIsNotNone(body, f"{table} is gone, so its icon names are unchecked")
            refs |= set(re.findall(r"icon:\s*['\"]([\w-]+)['\"]", body.group(1)))
            # TOAST_KIND is `ok: 'check-circle'`, i.e. the value *is* the icon
            if "ok:" in body.group(1):
                refs |= set(re.findall(r":\s*['\"]([\w-]+)['\"]", body.group(1)))

        missing = sorted(r for r in refs if f"i-{r}" not in symbols)
        self.assertEqual(missing, [], "icons referenced but never defined: " + ", ".join(missing))

    def test_no_color_emoji_in_the_interface(self):
        """Emoji are a font fallback, not a design decision.

        They sit on a different baseline and at a different width than the text
        beside them, ignore the theme, and change shape between Windows and macOS —
        which is exactly why "🎬 Movies & HLS" never lined up with "▶ YouTube".
        Monochrome dingbats (✓ ✕ ★ ›) are punctuation-like and still allowed.
        """
        bad = re.compile("[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF]")
        # A comment may quote an old emoji for context; only rendered markup counts.
        lines = [i for i, ln in enumerate(self.markup.split("\n"), 1) if bad.search(ln)]
        self.assertEqual(lines, [], f"color emoji on lines {lines[:12]}")

    def test_the_changelog_covers_the_shipped_version(self):
        """"Every release gets a visible What's-New entry" used to be a rule you
        either remembered or did not. Now it is a failing test: the version in
        app.py must be the first entry of the CHANGELOG the modal renders."""
        version = re.search(r'APP_VERSION\s*=\s*"([^"]+)"',
                            (INDEX.parent / "app.py").read_text(encoding="utf-8")).group(1)
        block = re.search(r"const CHANGELOG = \[(.*?)\n        \];", self.html, re.S)
        self.assertIsNotNone(block, "the CHANGELOG array is missing")
        first = re.search(r"ver:\s*'([\d.]+)'", block.group(1))
        self.assertEqual(
            first and first.group(1), version,
            f"v{version} has no What's-New entry at the top of the changelog",
        )

    def test_history_actions_and_summary_match_the_selected_view(self):
        clear_button = re.search(
            r'<button\b[^>]*id="clear-all-btn"[^>]*>(.*?)</button>',
            self.markup,
            re.S,
        )
        self.assertIsNotNone(clear_button, "the bulk history action is missing")
        self.assertIn("Move all to Trash", clear_button.group(1))

        self.assertIn("show('clear-all-btn', t === 'files')", self.html)

        update_counts = re.search(
            r"function updateHistCounts\(\) \{(.*?)\n\s*\}", self.html, re.S
        )
        self.assertIsNotNone(update_counts, "the History summary updater is missing")
        self.assertIn("getFilteredItems()", update_counts.group(1))

    def test_history_empty_states_offer_search_and_download_actions(self):
        render = re.search(
            r"function renderHistItems\(\) \{(.*?)\n\s*function toggleSelect",
            self.html,
            re.S,
        )
        self.assertIsNotNone(render, "the History renderer is missing")
        self.assertIn('onclick="clearSearch()"', render.group(1))
        self.assertIn("onclick=\"gotoTab('dl')\"", render.group(1))

    def test_privacy_copy_discloses_external_network_requests(self):
        visible = text_the_user_can_read(self.html).lower()
        self.assertIn("download requests connect to the source site", visible)
        self.assertIn("update checks may contact github and pypi", visible)
        self.assertIn("fonts are bundled with idlr", visible)
        self.assertNotIn("google fonts", visible)
        self.assertNotIn("nothing you do in idlr is transmitted anywhere", visible)


    def test_bundled_idlr_fonts_replace_webfonts(self):
        """IDLR Sans/Mono (customized Space Grotesk/Mono, OFL) are bundled: no Google Fonts, and
        every @font-face file the CSS names exists in assets/fonts."""
        root = INDEX.parent
        self.assertNotIn("fonts.googleapis.com", self.html)
        self.assertNotIn("Unbounded", self.html)
        self.assertNotIn("DM Sans", self.html)
        self.assertNotIn("DM Mono", self.html)
        referenced = re.findall(r"url\('assets/fonts/([^']+)'\)", self.html)
        self.assertGreaterEqual(len(referenced), 8)
        for name in referenced:
            self.assertTrue((root / "assets" / "fonts" / name).is_file(),
                            f"@font-face file missing: {name}")
        self.assertTrue((root / "assets" / "fonts" / "LICENSE.txt").is_file())
        self.assertTrue((root / "tools" / "customize_idlr_font.py").is_file())

    def test_security_alert_guidance_does_not_bypass_quarantine(self):
        root = INDEX.parent
        guide = (root / "docs" / "antivirus.md").read_text(encoding="utf-8").lower()
        readme = (root / "README.md").read_text(encoding="utf-8").lower()
        rust = (root / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8").lower()
        visible_ui = text_the_user_can_read(self.html).lower()

        self.assertIn("do not run it, restore it from quarantine", guide)
        self.assertIn("do not restore it, disable protection, or create an exclusion", readme)
        self.assertIn("do not restore it or add an antivirus exclusion", rust)
        self.assertIn("do not restore it or add an antivirus exclusion", self.html.lower())
        self.assertNotIn("allow the idlr files", readme + rust + visible_ui)
        self.assertNotIn("add an exclusion for the idlr folder", readme + rust + self.html.lower())

    def test_native_browser_view_is_opened_only_by_an_explicit_button(self):
        """The native window must not launch a second browser at startup."""
        rust = (INDEX.parent / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertNotIn("open_browser(&browser_url)", rust,
                         "the native app still opens the web view during setup")
        self.assertIn("fn open_browser_view", rust)
        self.assertIn("open_browser_view,", rust,
                      "the user action is not registered as a Tauri command")
        self.assertIn('id="open-browser-btn"', self.markup)
        self.assertIn('onclick="openBrowserView()"', self.markup)
        self.assertIn("invoke('open_browser_view')", self.html)
        self.assertIn("openBrowserButton.hidden = !(browserMode && window.__TAURI__?.core?.invoke)", self.html,
                      "the browser action should appear only in the native desktop window")

    def test_native_history_reveal_has_a_real_command_route(self):
        """A folder click in the native app must not fall through to the generic
        `Unknown IDLR command` response — the Python-only route was missing from
        the desktop API dispatcher."""
        rust = (INDEX.parent / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn('route != "/api/reveal"', rust)
        self.assertIn("reveal_request(state, &method, url, route, &body)", rust)
        self.assertIn("resolve_reveal_target(", rust)
        self.assertIn("open_reveal_target(&target)", rust)

    def test_indicator_elements_are_not_display_hidden(self):
        """A `display:none` indicator silently kills the whole animation."""
        for selector in (".tab-indicator", ".hist-indicator"):
            for block in re.findall(re.escape(selector) + r"[^{]*\{[^}]*\}", self.html, re.DOTALL):
                self.assertNotIn(
                    "display: none", block,
                    f"{selector} is hidden: {block.splitlines()[0]}",
                )


if __name__ == "__main__":
    unittest.main()


class StyleSheetShapeTests(unittest.TestCase):
    """The sheet has to stay parseable, not merely readable.

    One brace too many is invisible in a diff and unmistakable in the app: a stray
    `}` closes the enclosing block early, and in a stylesheet written by hand over
    months the rules that follow it can stop applying without any of their own text
    changing. `block_after`-style probes would keep passing, because they read
    declarations as text; only the shape of the whole sheet shows the damage.
    """

    def setUp(self):
        html = INDEX.read_text(encoding="utf-8")
        blocks = re.findall(r"<style\b[^>]*>(.*?)</style>", html,
                            re.DOTALL | re.IGNORECASE)
        self.styles = blocks
        # Comments go first: they quote CSS, and a `{` in a sentence is not a block.
        self.css = [without_css_comments(b) for b in blocks]

    def test_every_style_block_closes_what_it_opens(self):
        for n, css in enumerate(self.css, 1):
            depth = 0
            for line, text in enumerate(css.splitlines(), 1):
                for char in text:
                    if char == "{":
                        depth += 1
                    elif char == "}":
                        depth -= 1
                if depth < 0:
                    self.fail(f"style block {n} closes a block it never opened at "
                              f"line {line} — every rule after that line is being "
                              f"parsed inside the wrong selector")
            self.assertEqual(depth, 0,
                             f"style block {n} leaves {depth} block(s) open at the end")

    def test_the_sheet_is_one_block_with_real_rules(self):
        self.assertEqual(len(self.css), 1,
                         "index.html keeps its CSS in one <style> block; a second one "
                         "means two files of rules whose order decides what wins")
        rules = sum(b.count("{") for b in self.css)
        self.assertGreater(rules, 700, "the stylesheet lost most of its rules")


class PaintAndGeometryTests(unittest.TestCase):
    """Two things every other test here was blind to.

    The notification popover clipped its own last row because nothing capped the
    panel, and the settings sheen painted a red band over the cards beside it
    because the pseudo-element was never hidden and its row never clipped. Neither
    is a missing id or a dangling handler: they only ever showed up as an app that
    looked sloppy.

    The assertions read the block that follows an exact selector rather than
    parsing CSS. `index.html` keeps `@media` and `@keyframes` blocks, and any
    brace-walking parser gets its selector/body pairs wrong immediately after
    them — which is precisely where a duplicate rule likes to hide.
    """

    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        cls.markup = markup_without_scripts(cls.html)
        cls.visible = text_the_user_can_read(cls.html)
        cls.css = without_css_comments("\n".join(
            re.findall(r"<style\b[^>]*>(.*?)</style>", cls.html, re.DOTALL | re.IGNORECASE)))

    def block_after(self, marker, what):
        start = self.css.find(marker)
        self.assertNotEqual(start, -1, f"{marker!r} is gone — {what} is no longer checked")
        open_brace = self.css.index("{", start)
        return self.css[open_brace + 1:self.css.index("}", open_brace)]

    def blocks_after(self, marker, what):
        """Every body written for `marker`, in source order.

        `block_after` reads the first one, which is the right answer while a
        selector is declared once and wrong the moment it is declared twice — and
        a selector split between a plain rule and a media query is declared twice
        on purpose, so "is this true of the panel as rendered" has to be checked
        against the pair.
        """
        bodies = []
        at = 0
        while True:
            start = self.css.find(marker, at)
            if start == -1:
                break
            open_brace = self.css.index("{", start)
            bodies.append(self.css[open_brace + 1:self.css.index("}", open_brace)])
            at = open_brace
        self.assertTrue(bodies, f"{marker!r} is gone — {what} is no longer checked")
        return bodies

    @staticmethod
    def code_only(text):
        """`text` with block comments taken out.

        A guard that forbids a call has to read code, not prose: the comment that
        explains *why* the call is gone names it, and matching that would leave the
        test asserting nothing anyone could break again.
        """
        return re.sub(r"/\*.*?\*/", " ", text, flags=re.DOTALL)

    def js_function(self, name):
        """The body of `function name(...) { ... }`, brace-matched.

        CSS gets read by selector for the same reason: `index.html` is one file of
        hand-written markup, scripts and styles, and any extractor that counts
        braces without caring about strings gets lost in it. This one only skips
        over braces, which is enough for a body that closes itself.
        """
        match = re.search(r"\bfunction " + re.escape(name) + r"\s*\(", self.html)
        self.assertIsNotNone(match, f"function {name} is gone")
        open_brace = self.html.index("{", match.end())
        depth = 0
        for i in range(open_brace, len(self.html)):
            if self.html[i] == "{":
                depth += 1
            elif self.html[i] == "}":
                depth -= 1
                if depth == 0:
                    return self.html[open_brace + 1:i]
        self.fail(f"function {name} never closes")

    def test_the_notifications_panel_is_capped_and_the_list_scrolls(self):
        panel = self.block_after(".notif-popover {\n            width: min(392px",
                                 "the notification popover's size")
        self.assertIn("max-height", panel,
                      "an uncapped popover grows past the bottom of the window and its "
                      "own overflow:hidden eats the row you were reading")
        self.assertIn("display: flex", panel)
        self.assertEqual(
            len(re.findall(r"\.notif-popover \.pop-body \.notif-list\s*\{", self.css)), 1,
            "the list's geometry is declared more than once; whichever rule loses the "
            "cascade decides which theme clips rows")
        listed = self.block_after(".notif-popover .pop-body .notif-list {", "list scrolling")
        for declaration in ("overflow-y: auto", "flex: 1", "min-height: 0"):
            self.assertIn(declaration, listed,
                          f"without `{declaration}` the list is not the scroller")

    def test_shine_lives_only_on_download_now(self):
        """The settings/theme hover sweep is gone; Download Now is the one
        shine in the app (progress shimmer is a loading indicator)."""
        self.assertNotIn(".setting-row::after", self.css)
        self.assertNotIn(".theme-option::after", self.css)
        self.assertNotIn(".setting-row:hover::after", self.css)
        shine = self.block_after(".dl-btn::after {", "the Download Now shine")
        self.assertIn("linear-gradient(100deg", shine)
        self.assertIn("opacity: 0", shine, "shine only answers hover/focus")
        hover = self.block_after(".dl-btn:hover::after", "the shine on hover")
        self.assertIn("opacity: 1", hover)
        self.assertIn("body.reduce-motion .dl-btn::after { display: none; }", self.css,
                      "Calm Motion switches the shine off")
        self.assertIn(".prog-fill.active::after", self.css,
                      "progress shimmer is separate and stays")

    def test_nothing_animates_forever_behind_the_pages(self):
        self.assertNotIn("glowMove", self.html,
                         "an infinite 12s drift shows through every frosted panel and costs "
                         "a compositor frame until the app is closed")
        self.assertNotIn("animation", self.block_after(".glow {", "the ambient wash"),
                         ".glow still animates")

    def test_every_switch_row_has_the_parts_that_keep_it_honest(self):
        """A row loses its sub-text, its detail or its info button one refactor at a
        time, and the switch then quietly disagrees with its own caption."""
        switches = re.findall(r'<div class="setting-row[^"]*" id="row-([\w-]+)"[^>]*role="switch"',
                              self.markup)
        self.assertGreaterEqual(len(switches), 8,
                                "only found these switch rows: " + ", ".join(switches))
        for key in switches:
            parts = (
                ("switch", 'id="toggle-' + key + '"'),
                ("state text", 'id="sub-' + key + '"'),
                ("detail text", 'id="det-' + key + '"'),
                ("info button", 'id="info-btn-' + key + '"'),
                ("handler", "onclick=" + chr(34) + "toggleSetting('" + key + "')" + chr(34)),
                ("keyboard handler",
                 "onkeydown=" + chr(34) + "toggleKey(event,'" + key + "')" + chr(34)),
            )
            for part, pattern in parts:
                self.assertIn(pattern, self.markup, key + " has no " + part)
            for table in ("_settingHints", "_settingSubs"):
                body = re.search("const " + table + r" = \{(.*?)\};", self.html, re.DOTALL)
                self.assertIsNotNone(body, table + " disappeared")
                self.assertIn(key + ":", body.group(1), key + " is missing from " + table)

    def test_idlr_never_asks_the_browser_to_notify_for_it(self):
        """The user's words were "i dont want it use microsoft browser".

        A `new Notification(...)` raised from a page is drawn and *signed* by
        whatever engine shows that page: in the desktop app that is Edge's
        WebView2, so an IDLR download arrived labelled "Microsoft Edge" and
        needed a permission grant before it worked at all. The in-app bell,
        the toast and the badge are the notification now, so nothing may reach
        for the browser's API again — not the send, not the ask, not a row
        promising a state the app no longer controls.
        """
        code = self.code_only(self.html)
        for pattern in (r"new\s+Notification\s*\(", r"Notification\.requestPermission",
                        r"Notification\.permission"):
            self.assertNotRegex(code, pattern,
                                "notifications are IDLR's own UI; this reaches for the "
                                "browser's instead")
        for dead in ("row-os-notif", "notif-os-state", "requestNotifPermission",
                     "renderNotifPermissionRow", "notifyOS"):
            self.assertNotIn(dead, self.html, dead + " is left over from the browser path")

    def test_the_two_rail_panels_cannot_both_be_open(self):
        """The bell and the account chip sit side by side and both anchored their
        panel to `top: calc(100% + 12px)` of their own wrapper, so opening the
        notifications put a panel on top of the account menu, or under it."""
        notif = self.js_function("toggleNotifPopover")
        chip = self.js_function("toggleUserPopover")
        self.assertIn("closePopover", notif,
                      "opening the bell has to fold the account menu away first")
        self.assertIn("closeNotifPopover", chip,
                      "opening the account menu has to fold the bell away first")

    def test_desktop_popovers_open_beside_the_rail_not_down_it(self):
        """228px of sidebar cannot hold a 392px panel.

        Anchored inside the rail, the notification panel grew over the Info,
        Settings and account rows below the bell — the position the screenshots
        complained about. Desktop mode now pins both panels to the workspace
        beside the rail, at the rail's own width variable, so a change to the
        sidebar can never leave the panel behind.
        """
        flyout = "".join(self.blocks_after(
            "body.desktop-shell :is(.notif-popover, .user-popover) {",
            "the desktop flyout both panels share"))
        for declaration in ("position: fixed", "left: calc(var(--rail-w) + 14px)",
                            "max-height", "bottom: 18px"):
            self.assertIn(declaration, flyout, "the flyout lost " + declaration)
        rail = self.block_after("body.desktop-shell #main-app {", "the desktop grid")
        self.assertIn("var(--rail-w", rail,
                      "the grid still hard-codes the rail width the flyout aligns to")
        self.assertIn("body.desktop-shell { --rail-w: 228px; }", self.css,
                      "nothing defines the rail width the popover offsets itself by")

    def test_switches_do_not_move_the_thing_you_are_clicking(self):
        """Hover used to scale the whole 46px control, so the switch ran away
        under the pointer; the knob's curve ended at a `scale(1.08)` pop."""
        hover = self.block_after(".toggle-switch:hover {", "the switch hover state")
        self.assertNotIn("transform", hover,
                         "a hover transform moves the target mid-click; brighten it instead")
        knob = self.block_after(".toggle-knob {", "the knob travel")
        self.assertNotIn("1.8", knob,
                         "an overshoot that strong pushes the knob out of its slot")
        self.assertNotIn("togglePop", self.html,
                         "a keyframe on the state class replays whenever the row repaints")
        active = self.block_after(":is(.toggle-switch:active, .setting-row:active) .toggle-knob {",
                                  "the press feedback")
        self.assertIn("scaleX", active, "the press should stretch the knob, not the track")
        on_press = self.block_after(
            ":is(.toggle-switch:active, .setting-row:active) .toggle-switch.on .toggle-knob,",
            "the press feedback on a switch that is already on")
        self.assertIn("translateX(20px) scaleX(1.16)", on_press,
                      "the on-state press has to compose with the knob's travel — "
                      "scaleX alone would snap the knob back to the off end while "
                      "the row is held down")

    def test_every_switch_lands_in_the_same_column(self):
        right = self.block_after(".setting-row-right {", "the right-hand control column")
        for declaration in ("min-width: 78px", "justify-content: flex-end"):
            self.assertIn(declaration, right,
                          "without a column of its own the switch sits wherever the "
                          "caption happens to end, so rows do not line up")

    def test_one_writer_for_the_save_folder(self):
        """Three surfaces show the path — the download page, Settings and Info."""
        body = self.js_function("updatePathDisplay")
        for surface in ("path-txt", "sp-savepath", "info-savepath"):
            self.assertIn(surface, body, "the save folder is displayed without " + surface)
        _, sep, settings_row = self.markup.partition('id="row-save-path"')
        self.assertTrue(sep, "the Download folder row in Settings is gone")
        self.assertIn('onclick="changePath()"', settings_row[:900],
                      "Settings must open the same picker as the download page, not a "
                      "second, smaller dialog a desktop build could have skipped")
        _, sep, bar = self.markup.partition('<div class="path-bar"')
        self.assertTrue(sep, "the save-location bar on the download page is gone")
        for action in ("openSaveFolder()", "changePath()"):
            self.assertIn(action, bar[:1200], "the download page is missing " + action)

    def test_the_hero_has_no_second_site_list(self):
        """The Info dialog already lists what IDLR detects; the hero's Sites
        button was the same nine names behind a panel that covered the options."""
        for gone in ("sites-btn", "sites-panel", "renderSitesPanel", "toggleSitesPanel",
                     "idlr_sites_open"):
            self.assertNotIn(gone, self.html, gone + " belongs to the removed hero panel")
        self.assertIn('id="info-chips"', self.markup, "the chips in Info have to stay")
        self.assertIn("function renderInfoChips", self.html)
        self.assertIn("const SITES = [", self.html,
                      "the detector, the history thumbnails and the Info chips all read this")

    def test_settings_copy_describes_a_control_that_exists(self):
        """The blurb used to say "tap ⓘ" when the control is an SVG info button, and
        the alerts row promised an OS notification the webview may not deliver."""
        self.assertNotIn("\u24d8", self.visible,
                         "a sentence pointing at a glyph is not pointing at the icon button "
                         "that is actually there")
        self.assertIn("info button", self.visible)
        for line in re.findall(r"dlNotif: \[[^\]]*\]", self.html):
            self.assertNotIn("Notify when done", line,
                             "promises a system notification from a toggle that only feeds "
                             "the in-app list: " + line)


class RailAndLaunchTests(PaintAndGeometryTests):
    """The desktop rail redesign (v2.0.12) and the launch-speed fixes.

    The rail buttons were heavy filled cards stacked on the rail's own panel —
    "all big", in the user's words — with an invisible hover ghost and a native
    tooltip repeating the tab's own label. Launch had two stalls: the Google
    Fonts stylesheet render-blocked the first paint, and the packaged media
    worker's self-extraction was paid on the user's first click instead of
    during startup.
    """

    def test_fonts_no_longer_block_the_first_paint(self):
        head = self.html[:self.html.index("</head>")]
        self.assertIn('rel="preload" as="font"', head,
                      "the bundled IDLR fonts should start loading immediately")
        self.assertIn("assets/fonts/IDLRSans-Regular.woff2", head)
        self.assertNotIn("fonts.googleapis.com", head,
                         "fonts are bundled now; no webfont service may be contacted")
        self.assertIn("font-display: swap", head,
                      "without swap, text stays invisible until the fonts arrive")

    def test_rail_rows_are_ghosts_that_answer_hover_and_press(self):
        rest = self.block_after("body.desktop-shell .settings-trigger {",
                                "the rail row at rest")
        self.assertIn("background: transparent", rest,
                      "filled card-on-card rows are what made the rail read 'big'")
        self.assertIn("border: 1px solid transparent", rest)
        self.assertIn("height: 38px", rest, "the rail rows should be slimmer than 42px")
        hover = self.block_after("body.desktop-shell .settings-trigger:hover {",
                                 "the rail row hover")
        self.assertIn("rgba(255, 255, 255, .065)", hover,
                      "the white hover wash the redesign is built around")
        self.assertIn("transform: none", hover,
                      "a row that lifts on hover moves the click target from under "
                      "the pointer — the wash answers instead")
        press = self.block_after("body.desktop-shell .settings-trigger:active {",
                                 "the rail row press")
        self.assertIn("scale(.975)", press,
                      "a quick shallow squash, not the base rule's deep .92 dive")

    def test_rail_icons_animate_on_hover_but_never_forever(self):
        for marker, needle in (
            ("body.desktop-shell #notif-trigger:hover > .ico {", "scale(1.08)"),
            ("body.desktop-shell #settings-trigger:hover > .ico {", "scale(1.08)"),
            ("body.desktop-shell #info-trigger:hover > .ico {", "scale(1.14)"),
        ):
            self.assertIn(needle, self.block_after(marker, marker))
        bell = self.block_after("body.desktop-shell #notif-trigger:hover > .ico {",
                                "the bell hover")
        self.assertNotIn("infinite", bell,
                         "a bell that rings forever is an alarm, not an answer")
        self.assertNotIn("rotate(48deg)", self.css,
                         "the gear answers hover with scale, never a turn")
        self.assertIn("body.reduce-motion *", self.css,
                      "Calm Motion must keep collapsing these animations")

    def test_the_rail_hover_wash_is_actually_visible(self):
        ghost = self.block_after("body.desktop-shell .hover-ghost {",
                                 "the rail hover ghost")
        self.assertIn("rgba(255, 255, 255, .075)", ghost,
                      "the old .04 fill was invisible on the dark rail — hovering a "
                      "tab looked like nothing happened")

    def test_tabs_do_not_repeat_their_label_as_a_native_tooltip(self):
        """The auto-title pass made hovering History float a 'History' box over
        the row below it — the button already says its name."""
        self.assertIn("button.closest('.topnav, .hist-tabs')", self.html,
                      "tab buttons must be skipped by the title-attribute pass")

    def test_the_window_never_flashes_white_before_the_page_loads(self):
        config = json.loads((INDEX.parent / "src-tauri" / "tauri.conf.json")
                            .read_text(encoding="utf-8"))
        color = config["app"]["windows"][0].get("backgroundColor")
        self.assertEqual(color, "#050505",
                         "the webview background should match --bg so the window "
                         "is dark from its first frame")

    def test_the_media_worker_is_warmed_during_startup(self):
        rust = (INDEX.parent / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("idlr-worker-warmup", rust,
                      "the onefile helper's unpack should overlap the first paint, "
                      "not the user's first click")
        self.assertIn('api_request_for_state(&state, "GET", "/api/info?fresh=1", Value::Null)', rust,
                      "warmup must bypass the native-info shortcut and fill the cache")
        self.assertNotIn("warmup.unwrap()", rust,
                         "a warmup must never be able to take the app down with it")

    def test_no_fake_password_reveal(self):
        """Settings used to 'reveal' a hard-coded joke password. IDLR never
        stores the password, so the row must say that instead."""
        html = INDEX.read_text(encoding="utf-8")
        self.assertNotIn("Hunter2", html)
        self.assertIn("never stores your password", html)

    def test_whats_new_waits_until_the_app_is_open(self):
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("main-app')?.classList.contains('on')", html)

    def test_worker_commands_never_block_the_main_thread(self):
        """Regression for the "(Not Responding)" launch: synchronous Tauri
        commands run on the main thread, so api_request waiting on the
        worker mutex froze the window while the helper self-extracted."""
        rust = (INDEX.parent / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
        for command in ("api_request", "worker_status", "retry_worker", "select_folder"):
            self.assertIn(f"async fn {command}(", rust,
                          f"{command} must be async, not a main-thread command")
            self.assertNotIn(f"\nfn {command}(", rust)
        self.assertIn("spawn_blocking", rust)
        self.assertIn("recv_timeout", rust, "worker waits need a hard timeout")
        self.assertNotIn("self.output\n            .read_line", rust,
                         "unbounded read_line on the response stream is the freeze")
        self.assertIn("try_lock", rust,
                      "worker_status must not queue behind a busy helper")
        self.assertIn("fn native_info", rust,
                      "version/basics at load must not need the worker")
        self.assertIn("info_cache", rust)
        self.assertIn("worker_timeout(route)", rust)

    def test_appearance_order_device_and_aurum_migration(self):
        grid = re.search(r'id="theme-grid".*?</div>\s*<div class="settings-section-label">Downloads',
                         self.html, re.S)
        self.assertIsNotNone(grid, "appearance grid missing")
        values = re.findall(r'class="theme-option" data-theme="([a-z]+)"', grid.group(0))
        self.assertEqual(values[:3], ["idk", "light", "device"],
                         "Dark / Light / Device come first")
        self.assertEqual(values[3:], ["ocean", "sunset", "forest", "rosegold",
                                      "aurum", "neon", "matrix", "nord", "dracula"],
                         "optional styles follow in the same unseparated list")
        self.assertNotIn("premium", values, "Premium was renamed Aurum")
        self.assertIn(">Dark<", grid.group(0))
        self.assertIn(">Device<", grid.group(0))
        self.assertIn(">Aurum<", grid.group(0))
        self.assertIn("Optional", grid.group(0))
        self.assertIn("migrateThemeName", self.html)
        self.assertIn("name === 'premium' ? 'aurum'", self.html,
                      "saved Premium picks must migrate, not reset")
        self.assertIn("prefers-color-scheme: light", self.html,
                      "Device follows the OS")
        self.assertIn("data-appearance", self.html)

    def test_every_theme_repaints_surfaces_and_borders(self):
        for theme in ("light", "ocean", "sunset", "forest", "rosegold",
                      "aurum", "neon", "matrix", "nord", "dracula"):
            block = self.block_after(f'body[data-theme="{theme}"]', f"the {theme} theme")
            for var in ("--card:", "--card2:", "--s3:", "--s4:",
                        "--bdr:", "--bdr2:", "--fg:", "--fg3:", "--hero-a:"):
                self.assertIn(var, block, f"{theme} must set {var}, not just bg/accent")
        self.assertIn("linear-gradient(135deg, var(--hero-a)", self.css,
                      "hero gradient follows the theme (white-on-light was washed out)")
        self.assertNotIn("blur(32px)", self.css)
        self.assertNotIn("blur(24px)", self.css)

    def test_close_buttons_are_one_clean_set(self):
        close = self.block_after(".modal-close {", "the close button")
        self.assertIn("width: 36px", close)
        self.assertIn("height: 36px", close)
        hover = self.block_after(".modal-close:hover {", "the close hover")
        self.assertIn("#d90429", hover, "red hover like a window close")
        for selector in (".modal-close", ".notif-close", ".notif-del",
                         ".clear-search", ".toast-close"):
            self.assertIn(selector, self.css, f"{selector} is part of the × set")
        self.assertIn("toast-close", self.html, "toasts can be closed")
        # No rotate/spin on any close affordance.
        for m in re.finditer(r"\.(?:modal-close|notif-close|notif-del|clear-search|toast-close)[^{]*\{([^}]*)\}",
                             self.css):
            self.assertNotIn("rotate", m.group(1),
                             "× motion is fade/scale only")



class LanguageTests(unittest.TestCase):
    """22 languages: complete dictionaries, selector, persistence, RTL."""

    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        keys_match = re.search(r"const IDLR_I18N_KEYS = (\[.*?\]);\n", cls.html, re.DOTALL)
        values_match = re.search(r"const IDLR_I18N = (\{.*?\});\n", cls.html, re.DOTALL)
        keys = json.loads(keys_match.group(1)) if keys_match else []
        values = json.loads(values_match.group(1)) if values_match else {}
        cls.i18n = {code: dict(zip(keys, vals)) for code, vals in values.items()}
        cls.i18n_lengths = {code: len(vals) for code, vals in values.items()}
        cls.i18n_key_count = len(keys)

    def test_all_22_locales_present_with_native_names(self):
        for name in ("English", "Español (México)", "Español (España)",
                     "Français", "Deutsch", "Português", "Italiano",
                     "Nederlands", "Polski", "Українська", "Русский", "Türkçe",
                     "العربية", "हिन्दी", "বাংলা", "اردو", "Bahasa Indonesia",
                     "Tiếng Việt", "ไทย", "日本語", "한국어", "中文"):
            self.assertIn(name, self.html, f"language missing from menu: {name}")
        self.assertEqual(self.html.count('class="lang-option"'), 22)

    def test_translation_keys_complete_across_all_locales(self):
        expected = {"es-MX", "es-ES", "fr", "de", "pt", "it", "nl", "pl",
                    "uk", "ru", "tr", "ar", "hi", "bn", "ur", "id", "vi",
                    "th", "ja", "ko", "zh"}
        self.assertEqual(set(self.i18n), expected)
        key_sets = {code: set(d) for code, d in self.i18n.items()}
        reference = key_sets["fr"]
        self.assertGreater(len(reference), 600)
        for code, length in self.i18n_lengths.items():
            self.assertEqual(length, self.i18n_key_count,
                             f"{code} value count differs from key count")
        for code, keys in key_sets.items():
            self.assertEqual(keys, reference,
                             f"{code} dictionary keys differ from fr")
            for key, value in self.i18n[code].items():
                self.assertTrue(value.strip(), f"{code} empty translation: {key!r}")
                for placeholder in re.findall(r"\{\w+\}", key):
                    self.assertIn(placeholder, value,
                                  f"{code} lost placeholder {placeholder} in {key!r}")

    def test_mexican_and_peninsular_spanish_actually_differ(self):
        mx, es = self.i18n["es-MX"], self.i18n["es-ES"]
        differing = [k for k in mx if mx[k] != es[k]]
        self.assertGreater(len(differing), 40,
                           "the two Spanish variants must not be copies")

    def test_selector_persistence_and_rtl_wiring(self):
        self.assertIn('id="language-trigger"', self.html)
        self.assertIn('id="language-modal"', self.html)
        self.assertIn('id="row-language"', self.html)
        self.assertIn("localStorage.setItem('idlr_language'", self.html)
        self.assertIn("language: (typeof currentLanguage", self.html,
                      "language must persist per account/guest in prefs")
        self.assertIn("new Set(['ar', 'ur'])", self.html)
        self.assertIn("document.documentElement.dir", self.html)
        self.assertNotIn("🇲🇽", self.html, "flag chips are CSS-drawn, no emoji flags")

    def test_stats_panel_and_smooth_slider_present(self):
        for element_id in ("prog-pct", "prog-phase", "stat-downloaded",
                           "stat-speed", "stat-eta", "stat-elapsed", "stat-frag"):
            self.assertIn(f'id="{element_id}"', self.html)
        self.assertIn("requestAnimationFrame(_progTick)", self.html)
        self.assertIn("prog-sweep", self.html, "indeterminate sweep missing")
        self.assertIn("fmtBytes", self.html)


class DownloadOptionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_maximum_and_original_options_exist(self):
        self.assertIn('data-val="Maximum"', self.html)
        self.assertIn('data-val="original"', self.html)
        self.assertIn("Best video + best audio, merged", self.html)
        self.assertIn("Best source audio", self.html)
        self.assertIn("Original (no re-encode)", self.html)
        self.assertIn('id="mode-seg"', self.html)
        self.assertIn("mode-seg-pill", self.html)
        self.assertIn("opt-summary", self.html)


class HoverSelectionContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_red_selection_and_accents_everywhere(self):
        self.assertIn("input::selection, textarea::selection", self.html)
        self.assertIn("accent-color: var(--red)", self.html)
        self.assertIn("caret-color: var(--red)", self.html)
        self.assertIn(":focus-visible { outline: 2px solid var(--red)", self.html)

    def test_context_menu_and_browser_chooser_present(self):
        self.assertIn("ctx-menu", self.html)
        self.assertIn("Paste & download", self.html)
        self.assertIn('id="browser-modal"', self.html)
        self.assertIn('id="row-browser"', self.html)
        self.assertIn("idlr_browser", self.html)
        # No Edge toggle/behaviour in current UI chrome (historical
        # What's New notes may still name it accurately).
        markup = markup_without_scripts(self.html)
        self.assertNotIn("Microsoft Edge", markup)


class TextSizeTests(unittest.TestCase):
    """Text size setting: Small/Normal/Large/Extra large, persisted."""

    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_text_size_row_menu_and_persistence(self):
        self.assertIn('id="row-textsize"', self.html)
        self.assertIn('id="textsize-modal"', self.html)
        self.assertIn('id="settings-textsize-name"', self.html)
        self.assertIn("localStorage.setItem('idlr_text_size'", self.html)
        self.assertIn("localStorage.getItem('idlr_text_size')", self.html)
        self.assertIn("textSize: (typeof currentTextSize", self.html,
                      "text size must persist per account/guest in prefs")
        self.assertIn("setTextSize(p.textSize, { save: false })", self.html)

    def test_text_size_values_validated_with_normal_default(self):
        for code, scale in (("small", "0.9"), ("normal", "1"),
                            ("large", "1.12"), ("xlarge", "1.25")):
            self.assertIn(f"['{code}',", self.html)
            self.assertIn(scale, self.html)
        # Unknown values fall back to Normal, never an arbitrary zoom.
        self.assertIn("|| IDLR_TEXT_SIZES[1]", self.html)
        self.assertIn("document.documentElement.style.zoom", self.html)
        # Applied before first paint from the mirrored localStorage value.
        self.assertIn("document.documentElement.dataset.textSize", self.html)

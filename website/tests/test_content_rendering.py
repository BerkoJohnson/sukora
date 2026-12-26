"""Assert that every piece of published copy actually reaches a page.

Django templates fail silently on a missing key or a misspelled attribute, so a
renamed dictionary key renders an empty element and nothing complains. These
tests close that hole: each page is checked against the content module it
renders from, entry by entry.

If one of these fails, either the template references a key that no longer
exists, or the copy was changed without the template being updated.
"""
from __future__ import annotations

import re
from html import unescape

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.html import escape
from django.utils.text import slugify

from PIL import Image

from core.models import StaffInvite
from core.services.staff_invite_import import MOST_PEOPLE
from website import content, legal, pricing

CONTACTS = (
    "Eden Creative Systems",
    "ecreativesys.com",
    "+233 24 816 0391",
    "berkojohnson@gmail.com",
    "Developed by Eden Creative Systems (Edensys)",
)


@override_settings(ROOT_URLCONF="schoolsystem.urls_public")
class ContentRenderingTests(TestCase):
    def render(self, path: str) -> str:
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return response.content.decode("utf-8")

    def assert_rendered(self, body: str, text: str, where: str = "") -> None:
        """Compare against the HTML-escaped form of ``text``.

        Content is authored with ordinary punctuation (including apostrophes),
        which autoescaping rewrites on output; escaping the expectation keeps
        the comparison honest instead of forcing the copy to avoid apostrophes.
        """
        self.assertIn(escape(text), body, f"{where}: {text!r} not rendered")

    # ------------------------------------------------------------- home -----
    def test_home_renders_every_section_it_imports(self):
        body = self.render("/")

        for text in (content.HEADLINE, content.SUBHEADLINE, content.PRODUCT_SUMMARY):
            self.assert_rendered(body, text, "home")

        for screen in content.HOME_SCREENS:
            self.assert_rendered(body, screen["caption"], "home/screens")
            self.assert_rendered(body, screen["detail"], "home/screens")
            self.assert_rendered(body, screen["alt"], "home/screens")

        for link in content.NAV_LINKS:
            self.assert_rendered(body, link["label"], "home/nav")

        for marker in CONTACTS:
            self.assert_rendered(body, marker, "home/footer")

    def test_home_uses_project_screens_instead_of_synthetic_mockups(self):
        body = self.render("/")
        for screen in content.HOME_SCREENS:
            self.assertIn(f"/static/{screen['src']}", body)

        for fictional_example in (
            "Demo Senior High School",
            "EX-2026-0418",
            "All student initials, house names",
        ):
            self.assertNotIn(fictional_example, body)

    # --------------------------------------------------------- features -----
    def test_features_renders_every_capability_and_point(self):
        body = self.render("/features/")

        for feature in content.FEATURES:
            self.assert_rendered(body, feature["key"], "features/anchor")
            self.assert_rendered(body, feature["number"], "features")
            self.assert_rendered(body, feature["title"], "features")
            self.assert_rendered(body, feature["summary"], "features")
            self.assert_rendered(body, feature["benefit"], "features")
            self.assert_rendered(body, feature["badge"], "features/badge")
            for point in feature["points"]:
                self.assert_rendered(body, point, "features/points")

            if feature.get("screen"):
                self.assertIn(feature["screen"]["src"], body)
                self.assert_rendered(body, feature["screen"]["caption"], "features/screens")
                self.assert_rendered(body, feature["screen"]["alt"], "features/screens")

        for limit in content.NOT_INCLUDED:
            self.assert_rendered(body, limit, "features/limits")

    # --------------------------------------------------------- services -----
    def test_services_renders_every_item_and_the_provisional_note(self):
        body = self.render("/services/")

        self.assert_rendered(body, content.SERVICES_INTRO, "services")
        self.assert_rendered(body, content.SERVICES_PROVISIONAL_NOTE, "services")

        for item in content.SERVICES:
            self.assert_rendered(body, item["title"], "services")
            self.assert_rendered(body, item["body"], "services")

    # ---------------------------------------------------- how it works -----
    def test_how_it_works_renders_stages_preparation_and_notes(self):
        body = self.render("/how-it-works/")

        for step in content.STEPS:
            self.assert_rendered(body, step["title"], "how-it-works")
            self.assert_rendered(body, step["body"], "how-it-works")

        for item in content.ROLLOUT_PREPARATION:
            self.assert_rendered(body, item["title"], "how-it-works")
            self.assert_rendered(body, item["body"], "how-it-works")

    # ------------------------------------------------------------ faq ------
    def test_faq_renders_every_question_and_answer(self):
        body = self.render("/faqs/")
        for item in content.FAQS:
            self.assert_rendered(body, item["question"], "faq")
            self.assert_rendered(body, item["answer"], "faq")
            self.assert_rendered(body, item["category"], "faq/category")
            if item.get("related_url"):
                self.assert_rendered(body, item["related_label"], "faq/link")
                if item.get("related_anchor"):
                    self.assertIn(
                        f'href="{reverse(item["related_url"])}#{item["related_anchor"]}"',
                        body,
                    )

    # -------------------------------------------------------- contact ------
    def test_contact_renders_every_channel_and_guidance_item(self):
        body = self.render("/contact/")

        for text in (content.CONTACT_INTRO, content.CONTACT_RESPONSE_NOTE):
            self.assert_rendered(body, text, "contact")

        for item in content.CONTACT_HELPFUL:
            self.assert_rendered(body, item, "contact")

        for marker in CONTACTS:
            self.assert_rendered(body, marker, "contact")

    # -------------------------------------------------------- pricing ------
    @override_settings(PRICING_PUBLIC_ENABLED=False)
    def test_pricing_renders_structure_and_separate_charges(self):
        body = self.render("/pricing/")

        for text in (
            pricing.PUBLIC_DISCLAIMER,
            pricing.CONTACT_FOR_PRICING_HEADLINE,
            pricing.CONTACT_FOR_PRICING_BODY,
        ):
            self.assert_rendered(body, text, "pricing")

        for item in pricing.COMMERCIAL_STRUCTURE:
            self.assert_rendered(body, item["title"], "pricing")
            self.assert_rendered(body, item["body"], "pricing")

        for item in pricing.BILLING_QUESTIONS:
            self.assert_rendered(body, item, "pricing")

        for item in pricing.NOT_INCLUDED_IN_SUBSCRIPTION:
            self.assert_rendered(body, item, "pricing")

    # -------------------------------------------------------- privacy ------
    def test_privacy_renders_every_section_and_trust_statement(self):
        body = self.render("/privacy-policy/")

        self.assert_rendered(body, legal.PRIVACY_INTRO, "privacy")
        self.assert_rendered(body, legal.LEGAL_REVIEW_NOTICE, "privacy")
        self.assert_rendered(body, legal.LAST_UPDATED, "privacy")

        for section in legal.PRIVACY_SECTIONS:
            self.assert_rendered(body, section["heading"], "privacy")
            self.assert_rendered(body, section["body"], "privacy")

        for fact in content.TRUST_FACTS:
            self.assert_rendered(body, fact["title"], "privacy")
            self.assert_rendered(body, fact["body"], "privacy")

        self.assert_rendered(body, content.TRUST_LIMITS, "privacy")

    # ---------------------------------------------------------- terms ------
    def test_terms_renders_every_section_and_withheld_commitment(self):
        body = self.render("/terms-of-service/")

        self.assert_rendered(body, legal.TERMS_INTRO, "terms")
        self.assert_rendered(body, legal.LEGAL_REVIEW_NOTICE, "terms")
        self.assert_rendered(body, legal.LAST_UPDATED, "terms")

        for section in legal.TERMS_SECTIONS:
            self.assert_rendered(body, section["heading"], "terms")
            self.assert_rendered(body, section["body"], "terms")

        for item in legal.TERMS_WITHHELD:
            self.assert_rendered(body, item, "terms")

    # ---------------------------------------------------- legal anchors -----
    LEGAL_PAGES = (
        ("/privacy-policy/", legal.PRIVACY_SECTIONS),
        ("/terms-of-service/", legal.TERMS_SECTIONS),
    )

    def test_legal_contents_links_every_heading_and_nothing_else(self):
        """Each contents list must mirror the article, with no dead links.

        ``slugify`` is applied to display headings at render time, so a copy
        edit can silently produce a duplicate or empty ``id``. This asserts the
        rendered contract instead of trusting the filter: every article heading
        has one unique id, and the sidebar's in-page links match that set
        exactly (all headings, nothing missing, no targets that do not exist).
        """
        for path, sections in self.LEGAL_PAGES:
            with self.subTest(path=path):
                body = self.render(path)

                article = re.search(r"<article\b.*?</article>", body, re.S)
                aside = re.search(r"<aside\b.*?</aside>", body, re.S)
                self.assertIsNotNone(article, f"{path}: no article block")
                self.assertIsNotNone(aside, f"{path}: no sidebar block")

                heading_ids = re.findall(r'<h2 id="([^"]+)"', article.group(0))
                heading_count = len(re.findall(r"<h2\b", article.group(0)))
                toc_targets = re.findall(r'href="#([^"]+)"', aside.group(0))

                self.assertEqual(
                    len(heading_ids),
                    heading_count,
                    f"{path}: every article heading needs a non-empty id",
                )
                self.assertEqual(
                    len(set(heading_ids)),
                    len(heading_ids),
                    f"{path}: duplicate heading ids",
                )
                self.assertEqual(
                    sorted(toc_targets),
                    sorted(heading_ids),
                    f"{path}: contents links do not match the article headings",
                )

                for section in sections:
                    slug = slugify(section["heading"])
                    self.assertIn(
                        slug,
                        heading_ids,
                        f"{path}: no id for {section['heading']!r}",
                    )
                    self.assertIn(
                        slug,
                        toc_targets,
                        f"{path}: no contents link for {section['heading']!r}",
                    )

    # ----------------------------------------------------------- meta ------
    def test_every_page_has_a_meta_entry(self):
        for key in (
            "home",
            "features",
            "services",
            "how_it_works",
            "pricing",
            "faq",
            "contact",
            "demo_request",
            "privacy",
            "terms",
        ):
            with self.subTest(page=key):
                meta = content.PAGE_META.get(key)
                self.assertIsNotNone(meta, f"PAGE_META is missing {key!r}")
                self.assertTrue(meta.get("title"))
                self.assertTrue(meta.get("description"))
                # Long descriptions are truncated by search engines.
                self.assertLessEqual(len(meta["description"]), 320)
                # An em dash in a <title> mixes two topics badly; a pipe is fine.
                self.assertNotIn("—", meta["title"])

    def test_pages_do_not_reuse_a_title_or_description(self):
        titles = [meta["title"] for meta in content.PAGE_META.values()]
        descriptions = [meta["description"] for meta in content.PAGE_META.values()]
        self.assertEqual(len(titles), len(set(titles)))
        self.assertEqual(len(descriptions), len(set(descriptions)))


@override_settings(ROOT_URLCONF="schoolsystem.urls_public")
class WholeSchoolWordingTests(TestCase):
    """The public site describes the whole system and claims only what exists."""

    PAGES = (
        "/",
        "/features/",
        "/services/",
        "/how-it-works/",
        "/pricing/",
        "/faqs/",
        "/contact/",
        "/request-a-demo/",
        "/privacy-policy/",
        "/terms-of-service/",
    )
    OUTDATED = (
        "Dorm Management",
        "senior high school",
        "boarding system",
        "boarding management system",
        "boarding-management system",
        "No academic grading",
    )

    def test_no_page_calls_it_a_boarding_system(self):
        for path in self.PAGES:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            body = unescape(response.content.decode("utf-8")).lower()
            for phrase in self.OUTDATED:
                with self.subTest(path=path, phrase=phrase):
                    self.assertNotIn(phrase.lower(), body)

    def test_features_cover_the_whole_school_and_say_what_is_shs_only(self):
        features = {feature["key"]: feature for feature in content.FEATURES}
        self.assertLessEqual(
            {"admissions", "teaching", "fees", "welfare"}, features.keys()
        )
        for key in ("roll-call", "exeat", "gate"):
            self.assertIn("SHS and SHTS only", features[key]["badge"])
        self.assertEqual(
            [feature["number"] for feature in content.FEATURES],
            [f"{number:02}" for number in range(1, len(content.FEATURES) + 1)],
        )

    def test_every_picture_exists_and_none_is_left_unused(self):
        """The template fixes the size, so another shape would look stretched."""
        folder = settings.BASE_DIR / "static" / "img" / "eden" / "screens"
        screens = [f["screen"] for f in content.FEATURES if f.get("screen")]
        used = {screen["src"] for screen in (*screens, *content.HOME_SCREENS)}
        files = {f"img/eden/screens/{path.name}" for path in folder.iterdir()}
        self.assertEqual(used, files)
        for path in folder.iterdir():
            with self.subTest(picture=path.name), Image.open(path) as picture:
                self.assertAlmostEqual(
                    picture.width / picture.height, 1100 / 676, places=2
                )

    def test_staff_invitations_are_described_with_their_limits(self):
        features = {feature["key"]: feature for feature in content.FEATURES}
        points = " ".join(features["staff-invitations"]["points"])
        self.assertIn(f"up to {MOST_PEOPLE} at a time", points)
        self.assertIn(f"after {StaffInvite.lifetime_days()} days", points)
        self.assertIn(
            "Staff accounts and invitations",
            [section["heading"] for section in legal.PRIVACY_SECTIONS],
        )

    def test_every_faq_feature_link_opens_a_real_section(self):
        keys = {feature["key"] for feature in content.FEATURES}
        for item in content.FAQS:
            if item.get("related_anchor"):
                with self.subTest(question=item["question"]):
                    self.assertIn(item["related_anchor"], keys)

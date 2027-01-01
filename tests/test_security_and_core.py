#!/usr/bin/env python3
"""Stdlib security, privacy, and core behavior tests for bnleez Press™."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import brain_scanner  # noqa: E402
import server  # noqa: E402
import substack_sync  # noqa: E402


class TestDriveRootAndPrivacyFirewall(unittest.TestCase):
    def test_resolve_drive_root_never_widens_standard_vault(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            standard_vault = os.path.join(tmp, "alice", "Write")
            os.makedirs(standard_vault)
            with mock.patch.dict(os.environ, {"BNLEEZ_PRESS_DRIVE": "", "SUBSTACK_STUDIO_DRIVE": ""}, clear=False):
                with mock.patch.object(os.path, "isdir", side_effect=lambda p: p == standard_vault):
                    self.assertEqual(brain_scanner.resolve_drive_root(standard_vault), "")

    def test_resolve_drive_root_allows_explicit_w_write_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = os.path.join(tmp, "MyCloudDrive")
            vault = os.path.join(drive_root, "W", "Write")
            os.makedirs(vault)
            with mock.patch.dict(os.environ, {"BNLEEZ_PRESS_DRIVE": "", "SUBSTACK_STUDIO_DRIVE": ""}, clear=False):
                resolved = brain_scanner.resolve_drive_root(vault)
                self.assertEqual(resolved, os.path.realpath(drive_root))

    def test_is_sensitive_rel_path_blocks_private_and_hidden_paths(self) -> None:
        blocked = [
            "05_Knowledge_Base/Restricted/notes.md",
            "05_Knowledge_Base/Personal_Records/tax.md",
            "05_Knowledge_Base/People/alice.md",
            "Journal/2026-12-29.md",
            "Grades/fall.md",
            "Roster/class.md",
            "04_Archive/old.md",
            "99_System/Publishing/publication-manager.json",
            ".obsidian/workspace.json",
            "02_Creation/.secret.md",
            "01_Inbox/../04_Archive/old.md",
        ]
        for path in blocked:
            with self.subTest(path=path):
                self.assertTrue(brain_scanner.is_sensitive_rel_path(path))

        allowed = [
            "03_Outputs/Substack/my-draft.md",
            "02_Creation/Concepts_&_Themes/Pages/idea.md",
            "01_Inbox/Quick_Captures/thought.md",
        ]
        for path in allowed:
            with self.subTest(path=path):
                self.assertFalse(brain_scanner.is_sensitive_rel_path(path))


class TestSubstackSyncSecurity(unittest.TestCase):
    def test_get_json_refuses_non_https_urls(self) -> None:
        status, data = substack_sync._get_json("http://example.com", "/api/v1/posts", sid="connect.sid=secret123456")
        self.assertEqual(status, "error")
        self.assertIsNone(data)

    def test_fetch_substack_rejects_http_publication_url(self) -> None:
        res = substack_sync.fetch_substack(force=True, publication_url="http://myblog.substack.com")
        self.assertFalse(res["ok"])
        self.assertEqual(res["published"], [])


class TestYamlFrontmatterHardening(unittest.TestCase):
    def test_update_frontmatter_strips_newlines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drafts_dir = os.path.join(tmp, "03_Outputs", "Substack")
            os.makedirs(drafts_dir)
            draft_path = os.path.join(drafts_dir, "sample.md")
            with open(draft_path, "w", encoding="utf-8") as f:
                f.write("---\ntitle: Original\nstatus: draft\n---\n\nBody text.\n")

            with mock.patch.object(server, "VAULT", os.path.realpath(tmp)), \
                 mock.patch.object(server, "DRIVE_ROOT", ""), \
                 mock.patch.object(server, "SUBSTACK_DRAFTS_DIR", os.path.realpath(drafts_dir)):
                server._update_vault_frontmatter(
                    "03_Outputs/Substack/sample.md",
                    {"title": "Line1\ninjected_key: bad"},
                )

            with open(draft_path, encoding="utf-8") as f:
                updated = f.read()
            fm, body = brain_scanner.parse_frontmatter(updated)
            self.assertNotIn("injected_key", fm)
            self.assertEqual(fm["title"], "Line1 injected_key: bad")
            self.assertIn("Body text.", body)

    def test_config_driven_pillar_and_section_inference(self) -> None:
        custom_pillars = [
            {"name": "Alpha Strategy", "description": "Long-term product strategy and architecture"},
            {"name": "Builder Logs", "description": "Weekly hands-on engineering experiments"},
        ]
        custom_sections = [
            {"name": "Flagship"},
            {"name": "Builder Logs"},
            {"name": "Notes"},
        ]
        p = brain_scanner.infer_pillar("hands-on engineering experiments this week", [], pillars=custom_pillars)
        self.assertEqual(p, "Builder Logs")
        self.assertEqual(brain_scanner.infer_section(p, "article", sections=custom_sections), "Builder Logs")
        self.assertEqual(brain_scanner.infer_section("Alpha Strategy", "article", sections=custom_sections), "Flagship")
        self.assertEqual(brain_scanner.infer_section("Alpha Strategy", "note", sections=custom_sections), "Notes")
        # Fallback when no keywords match must still belong to configured pillars
        self.assertEqual(brain_scanner.infer_pillar("unrelated topic", [], pillars=custom_pillars), "Alpha Strategy")


class TestHttpServerSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="bnleez-press-test-")
        self.vault = os.path.realpath(os.path.join(self.tmpdir, "vault"))
        self.outside = os.path.realpath(os.path.join(self.tmpdir, "outside"))
        os.makedirs(os.path.join(self.vault, "03_Outputs", "Substack"))
        os.makedirs(os.path.join(self.vault, "01_Inbox", "Quick_Captures"))
        os.makedirs(os.path.join(self.vault, "04_Archive"))
        os.makedirs(os.path.join(self.vault, "05_Knowledge_Base", "People"))
        os.makedirs(os.path.join(self.vault, "Journal"))
        os.makedirs(os.path.join(self.vault, ".obsidian"))
        os.makedirs(self.outside)

        with open(os.path.join(self.vault, "03_Outputs", "Substack", "draft.md"), "w", encoding="utf-8") as f:
            f.write("---\ntitle: Public Draft\nstatus: draft\n---\n\nHello world.\n")
        with open(os.path.join(self.vault, "04_Archive", "archived.md"), "w", encoding="utf-8") as f:
            f.write("Archived secret.\n")
        with open(os.path.join(self.vault, "05_Knowledge_Base", "People", "person.md"), "w", encoding="utf-8") as f:
            f.write("Private person note.\n")
        with open(os.path.join(self.vault, "Journal", "entry.md"), "w", encoding="utf-8") as f:
            f.write("Private journal.\n")
        with open(os.path.join(self.vault, ".obsidian", "app.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        with open(os.path.join(self.outside, "secret.txt"), "w", encoding="utf-8") as f:
            f.write("TOP SECRET\n")
        with open(os.path.join(self.vault, "03_Outputs", "Substack", "evil.sh"), "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho hi\n")
        os.symlink(
            os.path.join(self.outside, "secret.txt"),
            os.path.join(self.vault, "01_Inbox", "Quick_Captures", "escape.md"),
        )

        self.patches = [
            mock.patch.object(server, "VAULT", self.vault),
            mock.patch.object(server, "DRIVE_ROOT", ""),
            mock.patch.object(server, "PUB_DIR", os.path.join(self.vault, "99_System", "Publishing")),
            mock.patch.object(server, "MANAGER_FILE", os.path.join(self.vault, "99_System", "Publishing", "publication-manager.json")),
            mock.patch.object(server, "SYNDICATION_FILE", os.path.join(self.vault, "99_System", "Publishing", "syndication.json")),
            mock.patch.object(server, "SUBSTACK_DRAFTS_DIR", os.path.join(self.vault, "03_Outputs", "Substack")),
            mock.patch.object(server, "SUBSTACK_QUEUE_DIR", os.path.join(self.vault, "03_Outputs", "Substack", "Queue")),
            mock.patch.object(server, "SUBSTACK_PUBLISHED_DIR", os.path.join(self.vault, "03_Outputs", "Substack", "Published")),
            mock.patch.object(server, "SUBSTACK_RETIRED_DIR", os.path.join(self.vault, "04_Archive", "Retired_Substack_Drafts")),
            mock.patch.object(server, "X_DRAFTS_DIR", os.path.join(self.vault, "03_Outputs", "X")),
            mock.patch.object(server, "X_QUEUE_DIR", os.path.join(self.vault, "03_Outputs", "X", "Queue")),
            mock.patch.object(server, "X_PUBLISHED_DIR", os.path.join(self.vault, "03_Outputs", "X", "Published")),
            mock.patch.object(server, "X_RETIRED_DIR", os.path.join(self.vault, "04_Archive", "Retired_X_Drafts")),
            mock.patch.object(server, "PERMANENT_NOTES_DIR", os.path.join(self.vault, "05_Knowledge_Base", "Permanent Notes")),
            mock.patch.object(server, "CHANGE_LOG_FILE", os.path.join(self.vault, "00_Context", "change-log.md")),
        ]
        server._BRAIN_CACHE["t"] = 0.0
        server._PUB_ARCHIVE_CACHE["t"] = 0.0
        server._X_PUB_ARCHIVE_CACHE["t"] = 0.0
        for p in self.patches:
            p.start()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.StudioHandler)
        self.port = self.httpd.server_port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _req(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        hdrs.setdefault("Host", f"127.0.0.1:{self.port}")
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, resp_headers, data

    def test_security_headers_present(self) -> None:
        status, headers, _ = self._req("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertIn("default-src 'self'", headers.get("content-security-policy", ""))

    def test_dns_rebinding_host_blocked(self) -> None:
        status, _, _ = self._req("GET", "/api/note?path=03_Outputs/Substack/draft.md", headers={"Host": "evil.example:47821"})
        self.assertEqual(status, 403)

    def test_api_note_allows_draft_and_blocks_private_traversal_and_symlinks(self) -> None:
        st, _, data = self._req("GET", "/api/note?path=03_Outputs/Substack/draft.md")
        self.assertEqual(st, 200)
        self.assertIn("Hello world.", json.loads(data)["content"])

        blocked_paths = [
            "01_Inbox/../04_Archive/archived.md",
            "05_Knowledge_Base/People/person.md",
            "Journal/entry.md",
            ".obsidian/app.json",
            "01_Inbox/Quick_Captures/escape.md",
            os.path.join(self.outside, "secret.txt"),
        ]
        for bad in blocked_paths:
            with self.subTest(path=bad):
                st, _, _ = self._req("GET", f"/api/note?path={bad}")
                self.assertIn(st, (403, 404))

    def test_post_csrf_protections(self) -> None:
        payload = json.dumps({"id": "nonexistent"}).encode("utf-8")

        # Missing/wrong Content-Type (simple cross-origin text/plain CSRF)
        st, _, _ = self._req("POST", "/api/items/remove", body=payload, headers={"Content-Type": "text/plain"})
        self.assertEqual(st, 415)

        # Cross-origin Origin header
        st, _, _ = self._req(
            "POST",
            "/api/items/remove",
            body=payload,
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
        )
        self.assertEqual(st, 403)

        # Cross-site Sec-Fetch-Site header
        st, _, _ = self._req(
            "POST",
            "/api/items/remove",
            body=payload,
            headers={"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(st, 403)

        # Legitimate same-origin JSON POST succeeds
        st, _, _ = self._req(
            "POST",
            "/api/items/remove",
            body=payload,
            headers={
                "Content-Type": "application/json",
                "Origin": f"http://127.0.0.1:{self.port}",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        self.assertEqual(st, 200)

    def test_api_open_blocks_outside_and_non_note_files(self) -> None:
        hdrs = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        with mock.patch.object(server, "_graphical_env", return_value=dict(os.environ)), \
             mock.patch.object(server.subprocess, "Popen") as popen_mock:
            # Outside vault
            st, _, _ = self._req(
                "POST",
                "/api/open",
                body=json.dumps({"target": os.path.join(self.outside, "secret.txt")}).encode(),
                headers=hdrs,
            )
            self.assertEqual(st, 403)
            popen_mock.assert_not_called()

            # Executable script inside vault
            st, _, _ = self._req(
                "POST",
                "/api/open",
                body=json.dumps({"target": "03_Outputs/Substack/evil.sh"}).encode(),
                headers=hdrs,
            )
            self.assertEqual(st, 403)
            popen_mock.assert_not_called()

            # Private Journal note inside vault
            st, _, _ = self._req(
                "POST",
                "/api/open",
                body=json.dumps({"target": "Journal/entry.md"}).encode(),
                headers=hdrs,
            )
            self.assertEqual(st, 403)
            popen_mock.assert_not_called()

            # Valid vault markdown note succeeds
            st, _, _ = self._req(
                "POST",
                "/api/open",
                body=json.dumps({"target": "03_Outputs/Substack/draft.md"}).encode(),
                headers=hdrs,
            )
            self.assertEqual(st, 200)
            self.assertTrue(popen_mock.called)

    def test_completed_off_substack_lifecycle(self) -> None:
        pages_dir = os.path.join(self.vault, "02_Creation", "Concepts_&_Themes", "Pages")
        queue_dir = os.path.join(self.vault, "03_Outputs", "Substack", "Queue", "Standalone")
        os.makedirs(pages_dir, exist_ok=True)
        os.makedirs(queue_dir, exist_ok=True)

        source_path = os.path.join(pages_dir, "Student Field Guide.md")
        with open(source_path, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "title: Student Field Guide\n"
                "type: concept\n"
                "status: active\n"
                "substack_status: outline\n"
                "---\n\n"
                + ("Detailed university setup guidance for students. " * 25)
                + "\n"
            )

        draft_path = os.path.join(queue_dir, "Student Field Guide.md")
        with open(draft_path, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "title: Student Field Guide\n"
                "type: output\n"
                "status: outline\n"
                "source_notes:\n"
                '  - "[[Student Field Guide]]"\n'
                "---\n\n"
                "Welcome! This is a standalone guide meant to be shared directly.\n"
            )

        fake_live = {
            "ok": True,
            "cookieStatus": "unconfigured",
            "draftsStatus": "unconfigured",
            "drafts": [],
            "published": [
                {
                    "title": "Student Field Guide",
                    "subtitle": "",
                    "date": "2026-12-20",
                    "ts": 1797724800,
                    "kind": "article",
                    "url": "https://example.substack.com/p/student-field-guide",
                    "sectionId": None,
                }
            ],
            "totalPublished": 1,
            "t": 1797724800,
        }

        hdrs = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }

        # 1. Sync vault draft into manager state (without live match first)
        with mock.patch.object(server, "fetch_substack", return_value={**fake_live, "published": [], "totalPublished": 0}):
            st, _, raw = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            payload = json.loads(raw)
        self.assertIn("completed", payload["stages"])
        self.assertIn("Shared Directly", payload["completedDestinations"])
        guide_item = next(i for i in payload["items"] if i["title"] == "Student Field Guide")
        self.assertEqual(guide_item["stage"], "outline")

        # 2. Mark item as Completed (Off-Substack) with destination
        st, _, upd_raw = self._req(
            "POST",
            "/api/items/update",
            body=json.dumps({
                "id": guide_item["id"],
                "stage": "completed",
                "completedDestination": "Shared Directly",
            }).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        updated_item = json.loads(upd_raw)["item"]
        self.assertEqual(updated_item["stage"], "completed")
        self.assertEqual(updated_item["completedDestination"], "Shared Directly")
        self.assertRegex(updated_item["completedDate"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertTrue(updated_item.get("ignoreAutoPublish"))

        # 3. Verify vault file stays in place and frontmatter is updated
        self.assertTrue(os.path.isfile(draft_path))
        with open(draft_path, encoding="utf-8") as f:
            draft_fm, draft_body = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(draft_fm.get("status"), "completed")
        self.assertEqual(draft_fm.get("substack_status"), "skipped")
        self.assertEqual(draft_fm.get("completed_destination"), "Shared Directly")
        self.assertRegex(str(draft_fm.get("completed_date") or ""), r"^\d{4}-\d{2}-\d{2}$")
        self.assertIn("standalone guide", draft_body)

        # 4. Verify upstream Pages/ source note gets substack_status: skipped while staying active
        with open(source_path, encoding="utf-8") as f:
            src_fm, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(src_fm.get("status"), "active")
        self.assertEqual(src_fm.get("substack_status"), "skipped")

        # 5. Verify live Substack match never auto-promotes or attaches matchedPublished to completed item
        with mock.patch.object(server, "fetch_substack", return_value=fake_live):
            st, _, raw2 = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            payload2 = json.loads(raw2)
        guide_after = next(i for i in payload2["items"] if i["id"] == guide_item["id"])
        self.assertEqual(guide_after["stage"], "completed")
        self.assertNotIn("matchedPublished", guide_after)
        self.assertEqual(payload2["autoReconciled"], [])

        # 6. Verify Open Brain scanner skips completed / skipped notes
        brain = brain_scanner.scan_open_brain(vault_path=self.vault, topics_path="", drive_root="")
        brain_titles = [s["title"] for s in brain["suggestions"]]
        self.assertNotIn("Student Field Guide", brain_titles)

        # 7. Reopen back to outline updates frontmatter and upstream source back from skipped
        st, _, _ = self._req(
            "POST",
            "/api/items/update",
            body=json.dumps({"id": guide_item["id"], "stage": "outline"}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        with open(draft_path, encoding="utf-8") as f:
            draft_fm2, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(draft_fm2.get("status"), "outline")
        self.assertEqual(draft_fm2.get("substack_status"), "outline")
        with open(source_path, encoding="utf-8") as f:
            src_fm2, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(src_fm2.get("substack_status"), "outline")

    def test_sync_discovers_preexisting_completed_vault_note(self) -> None:
        done_path = os.path.join(self.vault, "03_Outputs", "Substack", "finished-handout.md")
        with open(done_path, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "title: Finished Class Handout\n"
                "status: completed\n"
                "completed_date: 2026-12-28\n"
                "completed_destination: Classroom\n"
                "---\n\n"
                "Handout content.\n"
            )
        cfg = server._load_manager()
        changed = server._sync_vault_drafts_into_state(cfg)
        self.assertTrue(changed)
        found = next(i for i in cfg["items"] if i["title"] == "Finished Class Handout")
        self.assertEqual(found["stage"], "completed")
        self.assertEqual(found["completedDate"], "2026-12-28")
        self.assertEqual(found["completedDestination"], "Classroom")

    def test_move_to_permanent_notes_lifecycle(self) -> None:
        pages_dir = os.path.join(self.vault, "02_Creation", "Concepts_&_Themes", "Pages")
        queue_dir = os.path.join(self.vault, "03_Outputs", "Substack", "Queue", "Standalone")
        ctx_dir = os.path.join(self.vault, "00_Context")
        os.makedirs(pages_dir, exist_ok=True)
        os.makedirs(queue_dir, exist_ok=True)
        os.makedirs(ctx_dir, exist_ok=True)

        change_log = os.path.join(ctx_dir, "change-log.md")
        with open(change_log, "w", encoding="utf-8") as f:
            f.write("# Change Log\n")

        source_path = os.path.join(pages_dir, "Class Setup Guide.md")
        with open(source_path, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "title: Class Setup Guide\n"
                "type: concept\n"
                "status: active\n"
                "substack_status: outline\n"
                "---\n\n"
                + ("Pedagogical laboratory setup notes for university classes. " * 25)
                + "\n"
            )

        draft_path = os.path.join(queue_dir, "Class Setup Guide.md")
        with open(draft_path, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                'title: "Class Setup Guide"\n'
                "type: output\n"
                "format: essay\n"
                "content_type: article\n"
                "status: outline\n"
                "target: substack\n"
                'newsletter_section: "Field Notes & Tools"\n'
                'target_date: ""\n'
                'substack_url: ""\n'
                "workflow: write-first\n"
                "source_notes:\n"
                '  - "[[Class Setup Guide]]"\n'
                "tags:\n"
                "  - substack-essay\n"
                "  - teaching\n"
                "  - lens-decide\n"
                "---\n\n"
                "Permanent reference body for setting up classes.\n"
            )

        fake_live = {
            "ok": True,
            "cookieStatus": "unconfigured",
            "draftsStatus": "unconfigured",
            "drafts": [],
            "published": [],
            "totalPublished": 0,
            "t": 1797724800,
        }
        hdrs = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }

        with mock.patch.object(server, "fetch_substack", return_value=fake_live):
            st, _, raw = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            payload = json.loads(raw)
        item = next(i for i in payload["items"] if i["title"] == "Class Setup Guide")
        self.assertEqual(item["stage"], "outline")

        # Move to 05_Knowledge_Base/Permanent Notes/
        st, _, move_raw = self._req(
            "POST",
            "/api/items/move-permanent",
            body=json.dumps({"id": item["id"]}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        move_res = json.loads(move_raw)
        self.assertTrue(move_res["moved"])
        self.assertEqual(move_res["permanentPath"], "05_Knowledge_Base/Permanent Notes/Class Setup Guide.md")

        dest_abs = os.path.join(self.vault, "05_Knowledge_Base", "Permanent Notes", "Class Setup Guide.md")
        self.assertFalse(os.path.exists(draft_path))
        self.assertTrue(os.path.isfile(dest_abs))

        # Verify cleaned permanent note frontmatter and untouched body
        with open(dest_abs, encoding="utf-8") as f:
            perm_fm, perm_body = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(perm_fm.get("type"), "permanent")
        self.assertEqual(perm_fm.get("status"), "active")
        self.assertEqual(perm_fm.get("substack_status"), "not-for-substack")
        for removed_key in ("target", "workflow", "newsletter_section", "content_type", "target_date", "substack_url"):
            self.assertNotIn(removed_key, perm_fm)
        self.assertEqual(perm_fm.get("tags"), ["teaching", "lens-decide"])
        self.assertIn("Permanent reference body", perm_body)

        # Verify change-log audit entry
        with open(change_log, encoding="utf-8") as f:
            log_text = f.read()
        self.assertIn("bnleez Press Permanent Note", log_text)
        self.assertIn("05_Knowledge_Base/Permanent Notes/Class Setup Guide.md", log_text)

        # Verify upstream source note back-synced to not-for-substack
        with open(source_path, encoding="utf-8") as f:
            src_fm, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(src_fm.get("status"), "active")
        self.assertEqual(src_fm.get("substack_status"), "not-for-substack")

        # Verify card removed from Studio and neither note is suggested in Open Brain Ideas
        cfg = server._load_manager()
        self.assertFalse(any(i["id"] == item["id"] for i in cfg["items"]))
        self.assertTrue(any(m["permanentPath"] == "05_Knowledge_Base/Permanent Notes/Class Setup Guide.md" for m in cfg.get("permanentNoteMoves", [])))

        brain = brain_scanner.scan_open_brain(vault_path=self.vault, topics_path="", drive_root="")
        brain_titles = [s["title"] for s in brain["suggestions"]]
        self.assertNotIn("Class Setup Guide", brain_titles)

        # Collision safety: moving a second file with the same name auto-suffixes (2)
        with open(draft_path, "w", encoding="utf-8") as f:
            f.write("---\ntitle: Class Setup Guide\nstatus: outline\n---\n\nSecond copy.\n")
        with mock.patch.object(server, "fetch_substack", return_value=fake_live):
            st, _, raw2 = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            payload2 = json.loads(raw2)
        item2 = next(i for i in payload2["items"] if i["title"] == "Class Setup Guide")
        st, _, move_raw2 = self._req(
            "POST",
            "/api/items/move-permanent",
            body=json.dumps({"id": item2["id"]}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(move_raw2)["permanentPath"], "05_Knowledge_Base/Permanent Notes/Class Setup Guide (2).md")
        self.assertTrue(os.path.isfile(dest_abs))
        self.assertTrue(os.path.isfile(os.path.join(self.vault, "05_Knowledge_Base", "Permanent Notes", "Class Setup Guide (2).md")))

    def test_permanent_notes_excluded_by_default_and_manual_move_pruned(self) -> None:
        perm_dir = os.path.join(self.vault, "05_Knowledge_Base", "Permanent Notes")
        queue_dir = os.path.join(self.vault, "03_Outputs", "Substack", "Queue", "Standalone")
        os.makedirs(perm_dir, exist_ok=True)
        os.makedirs(queue_dir, exist_ok=True)

        # 1. Plain permanent note (no opt-in) -> excluded from Open Brain Ideas
        with open(os.path.join(perm_dir, "Everyday Reference.md"), "w", encoding="utf-8") as f:
            f.write("---\ntitle: Everyday Reference\ntype: permanent\nstatus: active\n---\n\n" + ("Evergreen knowledge note. " * 25) + "\n")

        # 2. Explicitly opted-in permanent note -> included in Open Brain Ideas
        with open(os.path.join(perm_dir, "Opted In Essay Seed.md"), "w", encoding="utf-8") as f:
            f.write("---\ntitle: Opted In Essay Seed\ntype: permanent\nstatus: active\npublish: true\n---\n\n" + ("Deliberately opted-in essay seed. " * 25) + "\n")

        brain = brain_scanner.scan_open_brain(vault_path=self.vault, topics_path="", drive_root="")
        titles = [s["title"] for s in brain["suggestions"]]
        self.assertNotIn("Everyday Reference", titles)
        self.assertIn("Opted In Essay Seed", titles)

        # 3. Manual move from 03_Outputs/Substack/Queue/ to Permanent Notes syncs location & path while keeping stage
        manual_src = os.path.join(queue_dir, "Manual Keeper.md")
        with open(manual_src, "w", encoding="utf-8") as f:
            f.write("---\ntitle: Manual Keeper\nstatus: outline\n---\n\nKeeper text.\n")
        cfg = server._load_manager()
        self.assertTrue(server._sync_vault_drafts_into_state(cfg))
        keeper_before = next(i for i in cfg["items"] if i["title"] == "Manual Keeper")
        self.assertEqual(keeper_before["location"], "substack")

        shutil.move(manual_src, os.path.join(perm_dir, "Manual Keeper.md"))
        self.assertTrue(server._sync_vault_drafts_into_state(cfg))
        keeper_after = next(i for i in cfg["items"] if i["title"] == "Manual Keeper")
        self.assertEqual(keeper_after["location"], "non-substack")
        self.assertEqual(keeper_after["format"], "note")
        self.assertEqual(keeper_after["stage"], "outline")
        self.assertEqual(keeper_after["vaultPath"], "05_Knowledge_Base/Permanent Notes/Manual Keeper.md")
        self.assertEqual(keeper_after["queueGroup"], "Permanent Notes")

    def test_decoupled_stage_and_location_sync(self) -> None:
        pages_dir = os.path.join(self.vault, "02_Creation", "Concepts_&_Themes", "Pages")
        queue_dir = os.path.join(self.vault, "03_Outputs", "Substack", "Queue", "Standalone")
        ctx_dir = os.path.join(self.vault, "00_Context")
        os.makedirs(pages_dir, exist_ok=True)
        os.makedirs(queue_dir, exist_ok=True)
        os.makedirs(ctx_dir, exist_ok=True)
        change_log = os.path.join(ctx_dir, "change-log.md")
        with open(change_log, "w", encoding="utf-8") as f:
            f.write("# Change Log\n")

        source_path = os.path.join(pages_dir, "Course Design Playbook.md")
        with open(source_path, "w", encoding="utf-8") as f:
            f.write("---\ntitle: Course Design Playbook\ntype: concept\nstatus: active\nsubstack_status: outline\n---\n\n" + ("Course design framework notes. " * 25) + "\n")

        draft_path = os.path.join(queue_dir, "Course Design Playbook.md")
        with open(draft_path, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                'title: "Course Design Playbook"\n'
                "type: output\n"
                "status: outline\n"
                "target: substack\n"
                'newsletter_section: "Field Notes & Tools"\n'
                "workflow: write-first\n"
                "source_notes:\n"
                '  - "[[Course Design Playbook]]"\n'
                "tags:\n"
                "  - substack-essay\n"
                "  - pedagogy\n"
                "---\n\n"
                "Working outline for course design.\n"
            )

        hdrs = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        fake_live = {
            "ok": True,
            "cookieStatus": "unconfigured",
            "draftsStatus": "unconfigured",
            "drafts": [],
            "published": [
                {
                    "title": "Course Design Playbook",
                    "subtitle": "",
                    "date": "2026-12-25",
                    "ts": 1798156800,
                    "kind": "article",
                    "url": "https://example.substack.com/p/course-design-playbook",
                    "sectionId": None,
                }
            ],
            "totalPublished": 1,
            "t": 1798156800,
        }

        # 1. Create a brand-new Non-Substack item directly in Permanent Notes
        st, _, create_raw = self._req(
            "POST",
            "/api/items",
            body=json.dumps({
                "title": "Evergreen Teaching Notes",
                "stage": "outline",
                "location": "non-substack",
                "format": "article",
                "createVaultDraft": True,
            }).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 201)
        created = json.loads(create_raw)["item"]
        self.assertEqual(created["location"], "non-substack")
        self.assertEqual(created["format"], "note")
        self.assertEqual(created["stage"], "outline")
        self.assertEqual(created["vaultPath"], "05_Knowledge_Base/Permanent Notes/Evergreen Teaching Notes.md")
        created_abs = os.path.join(self.vault, "05_Knowledge_Base", "Permanent Notes", "Evergreen Teaching Notes.md")
        self.assertTrue(os.path.isfile(created_abs))
        with open(created_abs, encoding="utf-8") as f:
            cfm, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(cfm.get("type"), "permanent")
        self.assertEqual(cfm.get("location"), "non-substack")
        self.assertEqual(cfm.get("substack_status"), "not-for-substack")

        # 2. Sync existing Substack draft, then switch its Location to non-substack while keeping Stage = outline
        with mock.patch.object(server, "fetch_substack", return_value={**fake_live, "published": [], "totalPublished": 0}):
            st, _, raw = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            payload = json.loads(raw)
        self.assertEqual(payload["locations"], ["substack", "x", "non-substack"])
        pb = next(i for i in payload["items"] if i["title"] == "Course Design Playbook")
        self.assertEqual(pb["location"], "substack")

        st, _, upd_raw = self._req(
            "POST",
            "/api/items/update",
            body=json.dumps({"id": pb["id"], "location": "non-substack"}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        upd = json.loads(upd_raw)
        self.assertTrue(upd["relocated"])
        self.assertEqual(upd["item"]["location"], "non-substack")
        self.assertEqual(upd["item"]["format"], "note")
        self.assertEqual(upd["item"]["stage"], "outline")
        self.assertEqual(upd["item"]["vaultPath"], "05_Knowledge_Base/Permanent Notes/Course Design Playbook.md")
        perm_abs = os.path.join(self.vault, "05_Knowledge_Base", "Permanent Notes", "Course Design Playbook.md")
        self.assertFalse(os.path.exists(draft_path))
        self.assertTrue(os.path.isfile(perm_abs))
        with open(perm_abs, encoding="utf-8") as f:
            pfm, pbody = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(pfm.get("type"), "permanent")
        self.assertEqual(pfm.get("format"), "note")
        self.assertEqual(pfm.get("content_type"), "note")
        self.assertEqual(pfm.get("status"), "outline")
        self.assertEqual(pfm.get("location"), "non-substack")
        self.assertEqual(pfm.get("substack_status"), "not-for-substack")
        self.assertEqual(pfm.get("tags"), ["pedagogy"])
        self.assertIn("Working outline for course design.", pbody)

        # Upstream source note gets substack_status: not-for-substack
        with open(source_path, encoding="utf-8") as f:
            sfm, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(sfm.get("substack_status"), "not-for-substack")

        # 3. Non-Substack item is NEVER auto-matched or auto-published by Substack sync
        pb_perm_id = upd["item"]["id"]
        with mock.patch.object(server, "fetch_substack", return_value=fake_live):
            st, _, raw2 = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            payload2 = json.loads(raw2)
        pb2 = next(i for i in payload2["items"] if i["id"] == pb_perm_id)
        self.assertEqual(pb2["stage"], "outline")
        self.assertEqual(pb2["location"], "non-substack")
        self.assertNotIn("matchedPublished", pb2)
        self.assertEqual(payload2["autoReconciled"], [])

        # 4. Update Stage while remaining in Permanent Notes (outline -> drafting), and reject Published
        st, _, _ = self._req(
            "POST",
            "/api/items/update",
            body=json.dumps({"id": pb_perm_id, "stage": "published"}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 400)

        st, _, _ = self._req(
            "POST",
            "/api/items/update",
            body=json.dumps({"id": pb_perm_id, "stage": "drafting"}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        with open(perm_abs, encoding="utf-8") as f:
            pfm2, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(pfm2.get("status"), "draft")
        self.assertEqual(pfm2.get("substack_status"), "not-for-substack")

        # 5. Switch Location back to substack -> relocates file back to 03_Outputs/Substack/
        st, _, back_raw = self._req(
            "POST",
            "/api/items/update",
            body=json.dumps({"id": pb_perm_id, "location": "substack"}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        back = json.loads(back_raw)
        self.assertTrue(back["relocated"])
        self.assertEqual(back["item"]["location"], "substack")
        self.assertEqual(back["item"]["vaultPath"], "03_Outputs/Substack/Course Design Playbook.md")
        back_abs = os.path.join(self.vault, "03_Outputs", "Substack", "Course Design Playbook.md")
        self.assertFalse(os.path.exists(perm_abs))
        self.assertTrue(os.path.isfile(back_abs))
        with open(back_abs, encoding="utf-8") as f:
            bfm, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(bfm.get("type"), "output")
        self.assertEqual(bfm.get("target"), "substack")
        self.assertEqual(bfm.get("location"), "substack")
        self.assertEqual(bfm.get("status"), "draft")

    def test_x_articles_full_lifecycle_and_reconcile_isolation(self) -> None:
        pages_dir = os.path.join(self.vault, "02_Creation", "Concepts_&_Themes", "Pages")
        ctx_dir = os.path.join(self.vault, "00_Context")
        os.makedirs(pages_dir, exist_ok=True)
        os.makedirs(ctx_dir, exist_ok=True)
        change_log = os.path.join(ctx_dir, "change-log.md")
        with open(change_log, "w", encoding="utf-8") as f:
            f.write("# Change Log\n")

        src_page = os.path.join(pages_dir, "AI Writing Judgment.md")
        with open(src_page, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                'title: "AI Writing Judgment"\n'
                "type: concept\n"
                "status: active\n"
                "destinations:\n"
                "  - x\n"
                "x_status: idea\n"
                "---\n\n"
                + ("Teaching writers how to keep their voice alongside AI tools. " * 25)
                + "\n"
            )

        # Dual-channel concept already published on Substack, still open for X adaptation
        dual_page = os.path.join(pages_dir, "Rubric Design Signal.md")
        with open(dual_page, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                'title: "Rubric Design Signal"\n'
                "type: concept\n"
                "status: active\n"
                "destinations:\n"
                "  - substack\n"
                "  - x\n"
                "substack_status: published\n"
                "x_status: idea\n"
                "---\n\n"
                + ("Formative rubrics help learners self-assess argument structure. " * 25)
                + "\n"
            )

        # 1. Open Brain scanner discovers X-only AND dual-channel Substack-published notes
        brain = brain_scanner.scan_open_brain(vault_path=self.vault, topics_path="", drive_root="")
        by_title = {s["title"]: s for s in brain["suggestions"]}
        self.assertIn("AI Writing Judgment", by_title)
        self.assertEqual(by_title["AI Writing Judgment"]["suggestedLocation"], "x")
        self.assertEqual(by_title["AI Writing Judgment"]["suggestedFormat"], "x-article")
        self.assertIn("Rubric Design Signal", by_title)
        self.assertEqual(by_title["Rubric Design Signal"]["suggestedLocation"], "x")
        self.assertIn("Ready for X adaptation", by_title["Rubric Design Signal"]["reasons"])

        hdrs = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }

        # 2. Create X Article draft in 03_Outputs/X/Queue/ from upstream concept note
        st, _, create_raw = self._req(
            "POST",
            "/api/items",
            body=json.dumps({
                "title": "AI Writing Judgment",
                "stage": "outline",
                "location": "x",
                "workflow": "write-first",
                "sourcePath": "02_Creation/Concepts_&_Themes/Pages/AI Writing Judgment.md",
                "createVaultDraft": True,
            }).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 201)
        x_item = json.loads(create_raw)["item"]
        self.assertEqual(x_item["location"], "x")
        self.assertEqual(x_item["format"], "x-article")
        self.assertEqual(x_item["vaultPath"], "03_Outputs/X/Queue/AI Writing Judgment.md")
        queue_abs = os.path.join(self.vault, "03_Outputs", "X", "Queue", "AI Writing Judgment.md")
        self.assertTrue(os.path.isfile(queue_abs))
        with open(queue_abs, encoding="utf-8") as f:
            raw_md = f.read()
        fm_q, body_q = brain_scanner.parse_frontmatter(raw_md)
        self.assertEqual(fm_q.get("target"), "x")
        self.assertEqual(fm_q.get("format"), "x-article")
        self.assertEqual(fm_q.get("x_status"), "outline")
        self.assertIn("## Companion X Promo Post (Optional)", body_q)

        # Upstream Pages note back-synced with x_status: outline (without touching substack_status)
        with open(src_page, encoding="utf-8") as f:
            src_fm, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(src_fm.get("x_status"), "outline")
        self.assertNotIn("substack_status", src_fm)

        # 3. Promote from 03_Outputs/X/Queue/ -> 03_Outputs/X/ Active Desk
        st, _, prom_raw = self._req(
            "POST",
            "/api/items/promote-active",
            body=json.dumps({"id": x_item["id"]}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        prom = json.loads(prom_raw)
        self.assertTrue(prom["moved"])
        self.assertEqual(prom["item"]["vaultPath"], "03_Outputs/X/AI Writing Judgment.md")
        self.assertEqual(prom["item"]["stage"], "drafting")
        self.assertFalse(os.path.exists(queue_abs))
        active_abs = os.path.join(self.vault, "03_Outputs", "X", "AI Writing Judgment.md")
        self.assertTrue(os.path.isfile(active_abs))

        # 4. Substack live sync with IDENTICAL title must NEVER auto-promote or match an X Article
        fake_live_collision = {
            "ok": True,
            "cookieStatus": "unconfigured",
            "draftsStatus": "unconfigured",
            "drafts": [],
            "published": [
                {
                    "title": "AI Writing Judgment",
                    "subtitle": "",
                    "date": "2027-01-01",
                    "ts": 1798761600,
                    "kind": "article",
                    "url": "https://example.substack.com/p/ai-writing-judgment",
                    "sectionId": None,
                }
            ],
            "totalPublished": 1,
            "t": 1798761600,
        }
        with mock.patch.object(server, "fetch_substack", return_value=fake_live_collision):
            st, _, state_raw = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            state_data = json.loads(state_raw)
        x_after_sync = next(i for i in state_data["items"] if i["id"] == x_item["id"])
        self.assertEqual(x_after_sync["stage"], "drafting")
        self.assertNotIn("matchedPublished", x_after_sync)
        self.assertEqual(state_data["autoReconciled"], [])

        # 5. Publish X Article -> moves to 03_Outputs/X/Published/, sets x_url, back-syncs upstream, appears in analytics
        x_live_url = "https://x.com/bnleez/status/1234567890"
        st, _, pub_raw = self._req(
            "POST",
            "/api/items/publish-x",
            body=json.dumps({
                "id": x_item["id"],
                "xUrl": x_live_url,
                "publishedDate": "2027-01-01",
            }).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        pub_res = json.loads(pub_raw)
        self.assertTrue(pub_res["moved"])
        self.assertEqual(pub_res["publishedPath"], "03_Outputs/X/Published/AI Writing Judgment.md")
        pub_abs = os.path.join(self.vault, "03_Outputs", "X", "Published", "AI Writing Judgment.md")
        self.assertFalse(os.path.exists(active_abs))
        self.assertTrue(os.path.isfile(pub_abs))
        with open(pub_abs, encoding="utf-8") as f:
            pfm, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(pfm.get("status"), "published")
        self.assertEqual(pfm.get("x_status"), "published")
        self.assertEqual(pfm.get("x_url"), x_live_url)

        with open(src_page, encoding="utf-8") as f:
            src_fm_pub, _ = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(src_fm_pub.get("x_status"), "published")
        self.assertEqual(src_fm_pub.get("x_url"), x_live_url)

        with mock.patch.object(server, "fetch_substack", return_value=fake_live_collision):
            st, _, state_raw2 = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            state_data2 = json.loads(state_raw2)
        self.assertEqual(state_data2["x"]["totalPublished"], 1)
        self.assertEqual(state_data2["analytics"]["channels"]["x"], 1)
        self.assertEqual(state_data2["analytics"]["channels"]["substack"], 1)
        self.assertTrue(any(p.get("channel") == "x" and p.get("url") == x_live_url for p in state_data2["published"]))

    def test_adapt_substack_to_x_and_archive_x_draft(self) -> None:
        ctx_dir = os.path.join(self.vault, "00_Context")
        os.makedirs(ctx_dir, exist_ok=True)
        change_log = os.path.join(ctx_dir, "change-log.md")
        with open(change_log, "w", encoding="utf-8") as f:
            f.write("# Change Log\n")

        hdrs = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        # Sync existing Substack draft from setUp ("Public Draft")
        empty_live = {
            "ok": True,
            "cookieStatus": "unconfigured",
            "draftsStatus": "unconfigured",
            "drafts": [],
            "published": [],
            "totalPublished": 0,
            "t": 1798761600,
        }
        with mock.patch.object(server, "fetch_substack", return_value=empty_live):
            st, _, raw = self._req("GET", "/api/state?force=1")
            self.assertEqual(st, 200)
            payload = json.loads(raw)
        sub_item = next(i for i in payload["items"] if i["title"] == "Public Draft")

        # 1. Adapt Substack draft -> X Article cross-post in 03_Outputs/X/Queue/
        st, _, adapt_raw = self._req(
            "POST",
            "/api/items/adapt-x",
            body=json.dumps({"id": sub_item["id"]}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 201)
        adapted = json.loads(adapt_raw)["item"]
        self.assertEqual(adapted["location"], "x")
        self.assertEqual(adapted["workflow"], "cross-post")
        self.assertEqual(adapted["format"], "x-article")
        self.assertEqual(adapted["vaultPath"], "03_Outputs/X/Queue/Public Draft.md")
        adapted_abs = os.path.join(self.vault, "03_Outputs", "X", "Queue", "Public Draft.md")
        self.assertTrue(os.path.isfile(adapted_abs))
        with open(adapted_abs, encoding="utf-8") as f:
            afm, abody = brain_scanner.parse_frontmatter(f.read())
        self.assertEqual(afm.get("workflow"), "cross-post")
        self.assertIn("Hello world.", abody)
        self.assertIn("## Companion X Promo Post (Optional)", abody)

        # Source Substack item gets spinoffs.xArticle = True
        cfg = server._load_manager()
        src_after = next(i for i in cfg["items"] if i["id"] == sub_item["id"])
        self.assertTrue(src_after.get("spinoffs", {}).get("xArticle"))

        # 2. Archive X draft -> moves to 04_Archive/Retired_X_Drafts/ & logs in change-log.md
        st, _, arch_raw = self._req(
            "POST",
            "/api/items/archive",
            body=json.dumps({"id": adapted["id"]}).encode("utf-8"),
            headers=hdrs,
        )
        self.assertEqual(st, 200)
        arch = json.loads(arch_raw)
        self.assertTrue(arch["moved"])
        self.assertEqual(arch["archivedPath"], "04_Archive/Retired_X_Drafts/Public Draft.md")
        self.assertTrue(os.path.isfile(os.path.join(self.vault, "04_Archive", "Retired_X_Drafts", "Public Draft.md")))
        with open(change_log, encoding="utf-8") as f:
            self.assertIn("04_Archive/Retired_X_Drafts/Public Draft.md", f.read())


class TestMangoEditorWindowWidth(unittest.TestCase):
    def test_editor_width_ratio_parsing(self) -> None:
        self.assertAlmostEqual(server._editor_width_ratio({}), server.DEFAULT_EDITOR_WIDTH_RATIO)
        self.assertAlmostEqual(server._editor_width_ratio({"BNLEEZ_PRESS_EDITOR_WIDTH_RATIO": "0.70"}), 0.70)
        self.assertAlmostEqual(server._editor_width_ratio({"BNLEEZ_PRESS_EDITOR_WIDTH_RATIO": "67.2"}), 0.672)
        self.assertAlmostEqual(server._editor_width_ratio({"BNLEEZ_PRESS_EDITOR_WIDTH_RATIO": "0.99"}), 0.85)
        self.assertAlmostEqual(server._editor_width_ratio({"BNLEEZ_PRESS_EDITOR_WIDTH_RATIO": "0.10"}), 0.35)
        self.assertIsNone(server._editor_width_ratio({"BNLEEZ_PRESS_EDITOR_WIDTH_RATIO": "0"}))
        self.assertIsNone(server._editor_width_ratio({"BNLEEZ_PRESS_EDITOR_WIDTH_RATIO": "off"}))

    def test_apply_mango_editor_width_dwindle_right_split(self) -> None:
        state = {
            "press_w": 951,
            "editor_w": 951,
            "dispatched": [],
        }

        def fake_mmsg(_bin: str, args: list[str], _env: dict[str, str], timeout: float = 1.5) -> dict:
            if args == ["get", "all-clients"]:
                return {
                    "clients": [
                        {
                            "id": 5,
                            "title": "bnleez Press — benjaminlstewart.com",
                            "appid": "vivaldi-127.0.0.1__-Default",
                            "monitor": "eDP-1",
                            "tags": [2],
                            "is_visible": True,
                            "is_focused": False,
                            "is_floating": False,
                            "is_fullscreen": False,
                            "is_maximized": False,
                            "is_minimized": False,
                            "x": 6,
                            "y": 58,
                            "width": state["press_w"],
                            "height": 1136,
                        },
                        {
                            "id": 116,
                            "title": "Word form.md - Write",
                            "appid": "omawrite",
                            "monitor": "eDP-1",
                            "tags": [2],
                            "is_visible": True,
                            "is_focused": True,
                            "is_floating": False,
                            "is_fullscreen": False,
                            "is_maximized": False,
                            "is_minimized": False,
                            "x": 6 + state["press_w"] + 6,
                            "y": 58,
                            "width": state["editor_w"],
                            "height": 1136,
                        },
                    ]
                }
            if args == ["get", "all-monitors"]:
                return {
                    "monitors": [
                        {
                            "name": "eDP-1",
                            "active_tags": [2],
                            "layout_symbol": "DW",
                            "tags": [{"index": 2, "is_active": True, "layout": "DW"}],
                        }
                    ]
                }
            if args[0] == "dispatch" and args[1].startswith("resizewin,"):
                state["dispatched"].append(args)
                dx = int(args[1].split(",")[1])
                # In Mango dwindle, positive dx grows left child (press) and shrinks right child (editor).
                state["press_w"] += dx
                state["editor_w"] -= dx
                return {"success": True}
            return {}

        with mock.patch.object(server, "_mmsg_json", side_effect=fake_mmsg):
            ok = server._apply_mango_editor_width(
                "/usr/bin/mmsg",
                {},
                press_id=5,
                editor_id=116,
                target_ratio=server.DEFAULT_EDITOR_WIDTH_RATIO,
                sleep_fn=lambda _s: None,
            )

        self.assertTrue(ok)
        self.assertEqual(state["editor_w"], 1278)
        self.assertEqual(state["press_w"], 624)
        self.assertEqual(state["dispatched"], [["dispatch", "resizewin,-327,+0", "client,116"]])

    def test_apply_mango_editor_width_noop_when_already_sized(self) -> None:
        dispatched: list[list[str]] = []

        def fake_mmsg(_bin: str, args: list[str], _env: dict[str, str], timeout: float = 1.5) -> dict:
            if args == ["get", "all-clients"]:
                return {
                    "clients": [
                        {
                            "id": 5, "title": "bnleez Press", "appid": "vivaldi-127.0.0.1__-Default",
                            "monitor": "eDP-1", "tags": [2], "is_visible": True, "is_floating": False,
                            "is_fullscreen": False, "is_maximized": False, "is_minimized": False,
                            "x": 6, "y": 58, "width": 624, "height": 1136,
                        },
                        {
                            "id": 116, "title": "Draft.md - Write", "appid": "omawrite",
                            "monitor": "eDP-1", "tags": [2], "is_visible": True, "is_floating": False,
                            "is_fullscreen": False, "is_maximized": False, "is_minimized": False,
                            "x": 636, "y": 58, "width": 1278, "height": 1136,
                        },
                    ]
                }
            if args == ["get", "all-monitors"]:
                return {"monitors": [{"name": "eDP-1", "active_tags": [2], "tags": [{"index": 2, "layout": "DW"}]}]}
            dispatched.append(args)
            return {"success": True}

        with mock.patch.object(server, "_mmsg_json", side_effect=fake_mmsg):
            ok = server._apply_mango_editor_width(
                "/usr/bin/mmsg", {}, 5, 116, server.DEFAULT_EDITOR_WIDTH_RATIO, sleep_fn=lambda _s: None
            )

        self.assertTrue(ok)
        self.assertEqual(dispatched, [])

    def test_apply_mango_editor_width_left_split_and_scroller(self) -> None:
        state = {"editor_w": 951, "press_w": 951, "dispatched": []}

        def fake_left(_bin: str, args: list[str], _env: dict[str, str], timeout: float = 1.5) -> dict:
            if args == ["get", "all-clients"]:
                return {
                    "clients": [
                        {
                            "id": 116, "title": "Draft.md - Write", "appid": "omawrite",
                            "monitor": "eDP-1", "tags": [2], "is_visible": True, "is_floating": False,
                            "is_fullscreen": False, "is_maximized": False, "is_minimized": False,
                            "x": 6, "y": 58, "width": state["editor_w"], "height": 1136,
                        },
                        {
                            "id": 5, "title": "bnleez Press", "appid": "vivaldi-127.0.0.1__-Default",
                            "monitor": "eDP-1", "tags": [2], "is_visible": True, "is_floating": False,
                            "is_fullscreen": False, "is_maximized": False, "is_minimized": False,
                            "x": 6 + state["editor_w"] + 6, "y": 58, "width": state["press_w"], "height": 1136,
                        },
                    ]
                }
            if args == ["get", "all-monitors"]:
                return {"monitors": [{"name": "eDP-1", "active_tags": [2], "tags": [{"index": 2, "layout": "T"}]}]}
            if args[0] == "dispatch" and args[1].startswith("resizewin,"):
                state["dispatched"].append(args)
                dx = int(args[1].split(",")[1])
                state["editor_w"] += dx
                state["press_w"] -= dx
                return {"success": True}
            return {}

        with mock.patch.object(server, "_mmsg_json", side_effect=fake_left):
            ok = server._apply_mango_editor_width(
                "/usr/bin/mmsg", {}, 5, 116, server.DEFAULT_EDITOR_WIDTH_RATIO, sleep_fn=lambda _s: None
            )
        self.assertTrue(ok)
        self.assertEqual(state["editor_w"], 1278)
        self.assertEqual(state["dispatched"], [["dispatch", "resizewin,+327,+0", "client,116"]])

        scroller_dispatched: list[list[str]] = []

        def fake_scroller(_bin: str, args: list[str], _env: dict[str, str], timeout: float = 1.5) -> dict:
            if args == ["get", "all-clients"]:
                return {
                    "clients": [
                        {
                            "id": 5, "title": "bnleez Press", "appid": "vivaldi-127.0.0.1__-Default",
                            "monitor": "eDP-1", "tags": [2], "is_visible": True, "is_floating": False,
                            "is_fullscreen": False, "is_maximized": False, "is_minimized": False,
                            "x": 6, "y": 58, "width": 951, "height": 1136, "scroller_proportion": 0.5,
                        },
                        {
                            "id": 116, "title": "Draft.md - Write", "appid": "omawrite",
                            "monitor": "eDP-1", "tags": [2], "is_visible": True, "is_floating": False,
                            "is_fullscreen": False, "is_maximized": False, "is_minimized": False,
                            "x": 963, "y": 58, "width": 951, "height": 1136, "scroller_proportion": 0.5,
                        },
                    ]
                }
            if args == ["get", "all-monitors"]:
                return {"monitors": [{"name": "eDP-1", "active_tags": [2], "tags": [{"index": 2, "layout": "S"}]}]}
            scroller_dispatched.append(args)
            return {"success": True}

        with mock.patch.object(server, "_mmsg_json", side_effect=fake_scroller):
            ok = server._apply_mango_editor_width(
                "/usr/bin/mmsg", {}, 5, 116, server.DEFAULT_EDITOR_WIDTH_RATIO, sleep_fn=lambda _s: None
            )
        self.assertTrue(ok)
        self.assertEqual(scroller_dispatched, [["dispatch", "set_proportion,0.672", "client,116"]])

    def test_select_editor_client_prefers_new_then_existing_hint(self) -> None:
        clients = [
            {
                "id": 5, "pid": 100, "appid": "vivaldi-127.0.0.1__-Default", "monitor": "eDP-1",
                "tags": [2], "is_visible": True, "is_floating": False, "is_fullscreen": False,
                "is_maximized": False, "is_minimized": False,
            },
            {
                "id": 116, "pid": 200, "appid": "omawrite", "monitor": "eDP-1",
                "tags": [2], "is_visible": True, "is_floating": False, "is_fullscreen": False,
                "is_maximized": False, "is_minimized": False,
            },
        ]
        # Before allow_existing, pre-existing omawrite is not selected when pid differs
        ed, is_new = server._select_editor_client(
            clients, 5, "eDP-1", 2, pre_client_ids={5, 116}, launched_pid=999,
            appid_hints={"omawrite"}, allow_existing=False,
        )
        self.assertIsNone(ed)
        self.assertFalse(is_new)

        # Once allow_existing is True (e.g. single-instance handoff exited), existing omawrite is selected
        ed, is_new = server._select_editor_client(
            clients, 5, "eDP-1", 2, pre_client_ids={5, 116}, launched_pid=999,
            appid_hints={"omawrite"}, allow_existing=True,
        )
        self.assertEqual(ed["id"], 116)
        self.assertFalse(is_new)

        # Brand new client is immediately selected with is_new=True
        ed, is_new = server._select_editor_client(
            clients, 5, "eDP-1", 2, pre_client_ids={5}, launched_pid=999,
            appid_hints={"omawrite"}, allow_existing=False,
        )
        self.assertEqual(ed["id"], 116)
        self.assertTrue(is_new)


if __name__ == "__main__":
    unittest.main()

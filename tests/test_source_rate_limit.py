import shutil
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from shiftino_platform.db import Database
from shiftino_platform.panel_sync import ATTENDANCE_WORKBOOK, PANEL_UPDATE, PanelSync
from shiftino_platform.sources import CdpClient, SourceError, _FETCH_INERTIA, _SESSION_READY, flatten_pages


class ShiftPaginationTests(TestCase):
    @staticmethod
    def page(*ids, total, complete=True):
        return {"data": [{"id": sid} for sid in ids], "props": {"shifts": {"total": total}},
                "source_complete": complete}

    def test_overlapping_pages_are_reloaded_in_disjoint_date_ranges(self):
        client = CdpClient()
        original = [self.page("a", "b", total=4, complete=False), self.page("b", "c", total=4)]
        left = [self.page("a", "b", total=2)]
        right = [self.page("c", "missing", total=2)]
        with patch.object(client, "_eval", side_effect=[(original, 0), (left, 0), (right, 0)]) as evaluate:
            pages = client.pages("shifts", {"date_from": "2026-12-12", "date_to": "2026-12-18"})
        self.assertIn('"date_to": "2026-12-15"', evaluate.call_args_list[1].args[0])
        self.assertIn('"date_from": "2026-12-16"', evaluate.call_args_list[2].args[0])
        self.assertEqual([row["id"] for row in flatten_pages(pages)], ["a", "b", "c", "missing"])
        self.assertEqual([(page["page"], page["last_page"], page["source_complete"]) for page in pages],
                         [(1, 2, False), (2, 2, True)])

    def test_single_day_with_missing_rows_is_retried_and_fails_if_still_incomplete(self):
        client = CdpClient()
        with patch.object(client, "_eval", return_value=([self.page("a", total=2)], 0)) as evaluate:
            with self.assertRaises(SourceError) as error:
                client.pages("shifts", {"date_from": "2026-12-12", "date_to": "2026-12-12"})
        self.assertEqual(error.exception.code, "INCOMPLETE_SOURCE")
        self.assertEqual(evaluate.call_count, 2)

    def test_shift_repeated_across_recovery_ranges_is_rejected(self):
        client = CdpClient()
        subset = [self.page("a", total=1)]
        with patch.object(client, "_eval", side_effect=[([], 0), (subset, 0), (subset, 0)]):
            with self.assertRaises(SourceError) as error:
                client.pages("shifts", {"date_from": "2026-12-12", "date_to": "2026-12-13"})
        self.assertEqual(error.exception.code, "INCOMPLETE_SOURCE")


class RateLimitTests(TestCase):
    @skipUnless(shutil.which("node"), "Node.js is needed to exercise browser JavaScript offline")
    def test_browser_reads_and_navigation(self):
        script = """
        const assert = require('node:assert/strict');
        const window = {}, base = 'https://example.test', location = {origin: base};
        let now = Date.UTC(2026, 0, 1), requests = 0, responses = [], waits = [];
        Date.now = () => now;
        Math.random = () => 0;
        const setTimeout = (fn, delay) => { waits.push(delay); now += delay; fn(); };
        const fetch = async () => { requests++; return responses.shift(); };
        const limited = header => new Response(null, {status: 429, headers: {'Retry-After': header}});
        const document = { readyState: 'complete', querySelector: () => null,
                           body: {innerText: '429 | Too Many Requests'} };
        const performance = {getEntriesByType: () => []};
        """ + _FETCH_INERTIA + """
        (async () => {
            for (const header of ['5', new Date(now + 10000).toUTCString()]) {
                responses = [limited(header), new Response('ok')];
                assert.equal((await fetchRead('/admin', {}, 30000)).status, 200);
            }
            assert.deepEqual(waits, [5000, 5000]);
            waits = [];
            responses = [limited('invalid'), limited(''), limited('')];
            await assert.rejects(fetchProps('/admin'), /SHIFTINO_RATE_LIMITED/);
            assert.deepEqual(waits, [2000, 4000]);
            assert.equal(requests, 7);
            await assert.rejects(fetchRead('/export', {}, 90000), /30 seconds/);
            assert.equal(requests, 7);
            now += 30000;
            responses = [limited('120')];
            await assert.rejects(fetchRead('/export', {}, 90000), /120 seconds/);
            assert.equal(requests, 8);
            assert.throws(() => """ + _SESSION_READY + """, /SHIFTINO_RATE_LIMITED/);
        })().catch(error => { console.error(error); process.exitCode = 1; });
        """
        result = subprocess.run(["node", "-"], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_existing_limited_tab_does_not_prompt_login_or_restart_source(self):
        client = CdpClient()
        limit = SourceError("Shiftino HTTP 429.", "RATE_LIMITED")
        with (
            patch.object(client, "admin_tab", return_value={}),
            patch.object(client, "_evaluate", side_effect=limit) as evaluate,
            patch.object(client, "open_admin_tab") as open_tab,
        ):
            with self.assertRaises(SourceError) as error:
                client.pages("shifts")
        self.assertEqual(error.exception.code, "RATE_LIMITED")
        evaluate.assert_called_once()
        open_tab.assert_not_called()

    def test_workbook_limit_stops_other_live_steps(self):
        with TemporaryDirectory() as directory, closing(Database(Path(directory) / "test.db")) as db:
            db.init()
            run = db.create_run(PANEL_UPDATE, "batch", None, None)
            client = Mock()
            client.shift_export.side_effect = SourceError("Try again in 120 seconds.", "RATE_LIMITED")
            panel = PanelSync(db)
            with patch("shiftino_platform.panel_sync.CdpClient", return_value=client):
                panel._run(run, "batch", "2026-01-01", "2026-01-01", (ATTENDANCE_WORKBOOK, "user_groups"), None)
            self.assertEqual([row["error_code"] for row in panel.status(run)["steps"]], ["RATE_LIMITED"] * 2)
            client.pages.assert_not_called()

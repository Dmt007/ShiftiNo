import json
import shutil
import subprocess
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from shiftino_platform import shift_activation
from shiftino_platform.db import Database
from shiftino_platform.sources import CdpClient, SourceError


class ActivationTests(TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.db.init()
        self.addCleanup(self.db.close)
        morning = ("Dispatch", "Shift (L)", "", "1405/09/14 07:00:00", "1405/09/14 19:00:00")
        night = ("Dispatch", "Shift (L)", "", "1405/09/14 19:00:00", "1405/09/15 07:00:00")
        self.batch = shift_activation.save_batch(self.db, {"AM": [morning], "PM": [night]})
        self.morning = dict(id="m", title="Shift (L)", task_name="Dispatch", start_date="2026-12-05 07:00:00",
                            end_date="2026-12-05 19:00:00", is_active=False)
        self.night = dict(self.morning, id="n", start_date="2026-12-05 19:00:00", end_date="2026-12-06 07:00:00")

    def test_exact_matching_across_pages_file_selection_and_retry(self):
        client = Mock()
        client.pages.return_value = [{"data": [dict(self.morning, title="Shift", id="similar"), self.night]},
                                     {"data": [self.morning]}]
        client.activate_shift.return_value = "activated"
        shift_activation.activate(self.db, self.batch, "AM", client)
        client.activate_shift.assert_called_once_with(self.morning)
        self.assertEqual([r["status"] for r in shift_activation.targets(self.db, self.batch, "all")],
                         ["activated", "pending"])
        client.activate_shift.reset_mock()
        client.activate_shift.side_effect = SourceError("Try again later.", "RATE_LIMITED")
        with self.assertRaises(SourceError):
            shift_activation.activate(self.db, self.batch, "all", client)
        client.activate_shift.assert_called_once_with(self.night)
        self.assertEqual(shift_activation.targets(self.db, self.batch, "PM")[0]["status"], "unconfirmed")
        self.assertEqual(shift_activation.batches(self.db)[1]["status"], "Activation unconfirmed")
        client.activate_shift.side_effect = None
        client.activate_shift.return_value = "already_active"
        shift_activation.activate(self.db, self.batch, "all", client)
        self.assertEqual(shift_activation.targets(self.db, self.batch, "PM")[0]["status"], "already_active")

    def test_ambiguous_missing_and_changed_details_do_not_toggle(self):
        client = Mock()
        for shifts, expected in [
            ([self.morning, dict(self.morning, id="duplicate")], "ambiguous"),
            ([dict(self.morning, start_date="2026-12-06 07:00:00")], "not_found"),
            ([dict(self.morning, end_date="2026-12-05 18:30:00")], "details_changed"),
        ]:
            client.pages.return_value = [{"data": shifts}]
            shift_activation.activate(self.db, self.batch, "AM", client)
            self.assertEqual(shift_activation.targets(self.db, self.batch, "AM")[0]["status"], expected)
        client.activate_shift.assert_not_called()

    def test_batch_status_uses_confirmed_shifts_and_includes_legacy_batches(self):
        batch = shift_activation.save_batch(self.db, {"AM": [
            ("FC", name, "", "1405/09/14 07:00:00", "1405/09/14 19:00:00") for name in ("One", "Two")]})
        with self.db.transaction() as conn:
            conn.execute("UPDATE opening_shifts SET status='already_active' WHERE batch_id=? AND title='One'", (batch,))
        summary = shift_activation.batches(self.db)[0]
        self.assertEqual((summary["active"], summary["status"], summary["downloadable"]), (1, "Partially active", 0))
        with self.db.transaction() as conn:
            conn.execute("UPDATE opening_shifts SET status='activated' WHERE batch_id=? AND title='Two'", (batch,))
        self.assertEqual(shift_activation.batches(self.db)[0]["status"], "Active")

    @skipUnless(shutil.which("node"), "Node.js is needed to exercise browser JavaScript offline")
    def test_live_detail_check_single_post_and_readback(self):
        client = CdpClient()
        with patch.object(client, "wait_for_session"), patch.object(client, "_evaluate", return_value="activated") as evaluate:
            client.activate_shift(self.morning)
        expression = evaluate.call_args.args[1]
        script = """
        const assert = require('node:assert/strict');
        const item = ITEM, location = {origin: ORIGIN}, window = {}, document = {cookie:'XSRF-TOKEN=abc',querySelector:()=>null};
        const navigator = {locks:{request:(_key,fn)=>fn()}};
        const setTimeout = fn => fn();
        let writes = 0, reads = 0;
        const DOMParser = class {parseFromString(page) {return {querySelector:()=>({getAttribute:()=>page})}}};
        const fetch = async (url, opts) => {
            if (opts.method === 'POST') {
                assert.equal(url, '/admin/shifts/m/toggle-active');
                assert.equal(opts.headers['X-XSRF-TOKEN'],'abc');
                writes++; item.is_active = !item.is_active;
                throw TypeError('response lost after server applied the toggle');
            }
            reads++; return new Response(JSON.stringify({props:{shift:item}}));
        };
        const activate = () => EXPR;
        (async () => {
            item.canceled_at = null;
            assert.equal(await activate(),'activated');
            assert.deepEqual([reads,writes],[2,1]);
            assert.equal(await activate(),'already_active');
            item.is_active = false; item.canceled_at = '2026-12-04';
            assert.equal(await activate(),'canceled');
            item.canceled_at = null; item.title += ' changed';
            assert.equal(await activate(),'details_changed');
            assert.equal(writes,1);
        })().catch(error=>{console.error(error);process.exitCode=1;});
        """.replace("ITEM", json.dumps(self.morning)).replace("ORIGIN", json.dumps(client.origin)).replace("EXPR", expression)
        check = subprocess.run(["node", "-"], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(check.returncode, 0, check.stderr)

from threading import Thread
from unittest import TestCase
from unittest.mock import patch

import start_shiftino_panel as launcher


class DesktopLauncherTests(TestCase):
    def test_collision_uses_another_port_and_relaunch_reuses_the_matching_build(self):
        with launcher.DesktopServer((launcher.HOST, 0), launcher.Handler) as old:
            Thread(target=old.serve_forever, daemon=True).start()
            try:
                with patch.object(launcher, "PANEL_PORT", old.server_port):
                    server, port = launcher.find_server("new-build")
                    self.assertGreater(port, old.server_port)
                    with server:
                        Thread(target=server.serve_forever, daemon=True).start()
                        try:
                            self.assertEqual(launcher.find_server("new-build"), (None, port))
                            self.assertEqual(launcher.probe(port, "HEAD", "/api/panel-build")[:2], (204, "new-build"))
                        finally:
                            server.shutdown()
            finally:
                old.shutdown()

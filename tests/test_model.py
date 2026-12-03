# SMCstylus CRD Bridge – tests for model.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import unittest

from crd_bridge.model import BridgeState, Transfer


class BridgeStateTest(unittest.TestCase):
    def test_queue_files_keeps_selected_recipients(self) -> None:
        state = BridgeState(device_name="Server Linux")

        queued = state.queue_files(["/tmp/brief.pdf"], ["Design Laptop", "Office PC"])

        self.assertEqual(queued[0].source, "Server Linux")
        self.assertEqual(queued[0].recipients, ("Design Laptop", "Office PC"))
        self.assertEqual(queued[0].state, "Queued")

    def test_queue_files_requires_online_recipient(self) -> None:
        with self.assertRaisesRegex(ValueError, "Select at least one online device"):
            BridgeState().queue_files(["/tmp/brief.pdf"], ["Android Tablet"])

    def test_transfer_filter_shows_only_matching_state(self) -> None:
        state = BridgeState()

        self.assertEqual(len(state.devices), 20)
        self.assertEqual(len(state.transfers), 20)
        self.assertEqual(len(state.visible_transfers("Queued")), 7)
        self.assertEqual(len(state.visible_transfers("Transferring")), 7)
        self.assertEqual(len(state.visible_transfers("Completed")), 6)

    def test_demo_devices_cover_requested_platforms(self) -> None:
        state = BridgeState()
        self.assertEqual(len(state.devices), 20)
        platforms = {device.platform for device in state.devices}
        self.assertIn("Android 15", platforms)
        self.assertIn("Raspberry Pi OS", platforms)
        self.assertIn("macOS 15", platforms)

    def test_transition_targets_identity_not_duplicate_filename_or_filtered_row(self) -> None:
        first = Transfer("brief.pdf", "Server", ("Design Laptop",))
        second = Transfer("brief.pdf", "Server", ("Design Laptop",), "Transferring", 47, "2 MB", "3 MB/s", "00:00:01")
        state = BridgeState(transfers=[first, second])
        selected = state.visible_transfers("Transferring")[0]
        self.assertNotEqual(first.transfer_id, second.transfer_id)

        paused = state.transition_transfer(selected.transfer_id, "pause")

        self.assertIs(state.transfers[0], first)
        self.assertEqual(second.state, "Transferring")
        self.assertIsNot(paused, second)
        self.assertEqual(paused.transfer_id, second.transfer_id)
        self.assertEqual(paused.state, "Paused")
        self.assertEqual(paused.progress, 47)
        self.assertEqual((paused.speed, paused.eta), ("—", "—"))
        self.assertEqual(state.visible_transfers("Paused"), [paused])

    def test_start_pause_resume_cancel_preserve_identity_and_progress(self) -> None:
        transfer = Transfer("brief.pdf", "Server", ("Design Laptop",), progress=25)
        state = BridgeState(transfers=[transfer])
        for action, expected in (("start", "Transferring"), ("pause", "Paused"), ("resume", "Transferring"), ("cancel", "Cancelled")):
            with self.subTest(action=action):
                updated = state.transition_transfer(transfer.transfer_id, action)
                self.assertEqual(updated.state, expected)
                self.assertEqual(updated.transfer_id, transfer.transfer_id)
                self.assertEqual(updated.progress, 25)
                self.assertEqual((updated.speed, updated.eta), ("—", "—"))
        self.assertEqual(state.visible_transfers("Cancelled"), [updated])

    def test_cancel_is_available_for_each_nonterminal_state(self) -> None:
        for name in ("Queued", "Transferring", "Paused"):
            with self.subTest(state=name):
                transfer = Transfer("brief.pdf", "Server", ("Design Laptop",), state=name, progress=60)
                state = BridgeState(transfers=[transfer])
                cancelled = state.transition_transfer(transfer.transfer_id, "cancel")
                self.assertEqual(cancelled.state, "Cancelled")
                self.assertEqual(cancelled.progress, 60)

    def test_illegal_transitions_do_not_change_transfers(self) -> None:
        invalid = {
            "Queued": ("pause", "resume"),
            "Transferring": ("start", "resume"),
            "Paused": ("start", "pause"),
            "Completed": ("start", "pause", "resume", "cancel"),
            "Cancelled": ("start", "pause", "resume", "cancel"),
        }
        for name, actions in invalid.items():
            transfer = Transfer("brief.pdf", "Server", ("Design Laptop",), state=name)
            state = BridgeState(transfers=[transfer])
            for action in actions:
                with self.subTest(state=name, action=action), self.assertRaises(ValueError):
                    state.transition_transfer(transfer.transfer_id, action)
                self.assertIs(state.transfers[0], transfer)

    def test_unknown_id_or_action_does_not_change_transfers(self) -> None:
        transfer = Transfer("brief.pdf", "Server", ("Design Laptop",))
        state = BridgeState(transfers=[transfer])
        for transfer_id, action in (("missing", "start"), (transfer.transfer_id, "delete"), (transfer.transfer_id, "START")):
            with self.subTest(action=action, transfer_id=transfer_id), self.assertRaises(ValueError):
                state.transition_transfer(transfer_id, action)
            self.assertIs(state.transfers[0], transfer)

    def test_global_pause_overlays_running_only_and_preserves_individual_pause(self) -> None:
        queued = Transfer("queued.pdf", "Server", ("Design Laptop",))
        running = Transfer("running.pdf", "Server", ("Design Laptop",), "Transferring", 50)
        paused = Transfer("paused.pdf", "Server", ("Design Laptop",), "Paused", 30)
        done = Transfer("done.pdf", "Server", ("Design Laptop",), "Completed", 100)
        cancelled = Transfer("cancelled.pdf", "Server", ("Design Laptop",), "Cancelled", 10)
        transfers = [queued, running, paused, done, cancelled]
        state = BridgeState(transfers=list(transfers), paused=True)

        self.assertEqual(state.visible_transfers("Paused"), [running, paused])
        self.assertEqual(state.visible_transfers("Transferring"), [])
        self.assertEqual(state.visible_transfers("Queued"), [queued])
        self.assertEqual(state.visible_transfers("Completed"), [done])
        self.assertEqual(state.visible_transfers("Cancelled"), [cancelled])
        for transfer, action in ((queued, "start"), (paused, "resume")):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "Resume all transfers"):
                state.transition_transfer(transfer.transfer_id, action)
        self.assertEqual(state.transfers, transfers)

        state.paused = False
        self.assertEqual(state.visible_transfers("Transferring"), [running])
        self.assertEqual(state.visible_transfers("Paused"), [paused])

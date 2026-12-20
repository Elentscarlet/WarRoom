import unittest

from server.warroom_server.transport import ClientSession, RoomManager


def vote(client, cid, vote_id="", approve=True):
    return client.handle_message({
        "type": "vote_surrender", "country_id": cid, "approve": approve, "vote_id": vote_id,
    })["state"]


class SurrenderTests(unittest.TestCase):
    def setUp(self):
        manager = RoomManager()
        self.host, self.ally, self.enemy, self.observer = [
            ClientSession(player_id=pid, room_manager=manager, writer=object())
            for pid in ("host", "ally", "enemy", "observer")
        ]
        lobby = self.host.handle_message({"type": "create_room", "scenario_id": "global_war"})["lobby"]
        for client in (self.ally, self.enemy, self.observer):
            client.handle_message({"type": "join_room", "room_id": lobby["room_id"]})
        for client, cid in ((self.host, "GER"), (self.host, "JPN"), (self.ally, "ITA"), (self.enemy, "SOV")):
            client.handle_message({"type": "select_room_country", "country_id": cid})
        self.host.handle_message({"type": "start_room_match"})

    def test_one_vote_per_player_and_private_to_alliance(self):
        first = vote(self.host, "GER")
        poll = first["surrender_votes"]["axis"]
        self.assertEqual((poll["count"], poll["total"]), (1, 2))
        self.assertIsNone(vote(self.host, "JPN", poll["id"])["game_winner"])
        for client in (self.enemy, self.observer):
            self.assertFalse(client.handle_message({"type": "get_state"})["state"]["surrender_votes"])
            with self.assertRaises(PermissionError):
                vote(client, "ITA", poll["id"])
        final = vote(self.ally, "ITA", poll["id"])
        self.assertEqual(final["game_winner"], "allies")
        self.assertFalse(final["surrender_votes"])
        with self.assertRaises(ValueError):
            vote(self.enemy, "SOV")
        self.assertEqual(self.host.handle_message({"type": "get_state"})["state"]["game_winner"], "allies")

    def test_reject_withdraw_and_stale_approval(self):
        first = vote(self.host, "GER")["surrender_votes"]["axis"]["id"]
        self.assertFalse(vote(self.ally, "ITA", first, False)["surrender_votes"])
        second = vote(self.host, "GER")["surrender_votes"]["axis"]["id"]
        with self.assertRaises(ValueError):
            vote(self.ally, "ITA", first)
        self.assertFalse(vote(self.host, "GER", second, False)["surrender_votes"])
        self.assertEqual(vote(self.enemy, "SOV")["game_winner"], "axis")

    def test_offline_player_does_not_block_and_takeover_resets_vote(self):
        # Disconnect resets any active vote rather than silently passing it,
        # and remaining online players are not permanently blocked by offline teammates.
        vote(self.host, "GER")
        self.ally._leave_current_room(reconnecting=True)
        after_drop = self.host.handle_message({"type": "get_state"})["state"]
        self.assertFalse(after_drop["surrender_votes"])
        self.assertIsNone(after_drop["game_winner"])
        # Observer takes over ITA -> now 2 online axis voters; takeover resets any vote.
        self.observer.handle_message({"type": "select_room_country", "country_id": "ITA"})
        pending = vote(self.host, "GER")
        self.assertEqual(pending["surrender_votes"]["axis"]["total"], 2)
        self.observer._leave_current_room(reconnecting=True)
        # Re-initiating while teammate is offline succeeds with online voters only.
        self.assertEqual(vote(self.host, "GER")["game_winner"], "allies")

    def test_solo_surrender(self):
        solo = ClientSession(player_id="solo", room_manager=RoomManager())
        solo.handle_message({"type": "start_solo", "country_id": "GER", "scenario_id": "eastern_front"})
        self.assertEqual(vote(solo, "GER")["game_winner"], "allies")

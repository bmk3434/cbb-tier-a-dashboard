import unittest
from cbb_situational_features import History


def game(gid,tip,home,away,**extra):
    return dict(game_id=str(gid),start_utc=tip,home_team_id=str(home),away_team_id=str(away),**extra)


class SituationalTests(unittest.TestCase):
    def test_rest_workload_travel_and_overtime(self):
        history=[
            game(1,"2026-11-24T23:00:00Z",3,1,status="final",final_observed_utc="2026-11-25T02:00:00Z",
                 venue_verified=True,venue_type="home"),
            game(2,"2026-11-27T23:00:00Z",4,1,status="final",final_observed_utc="2026-11-28T02:00:00Z",
                 went_overtime="true",venue_verified=True,venue_type="home",latitude=40.7128,longitude=-74.006,
                 timezone="America/New_York",elevation_ft=30),
            game(3,"2026-11-23T23:00:00Z",2,5,status="final",final_observed_utc="2026-11-24T02:00:00Z",
                 venue_verified=True,venue_type="home"),
        ]
        t=game(4,"2026-11-28T23:00:00Z",1,2,observed_utc="2026-11-28T16:00:00Z",
               venue_verified=True,venue_type="home",latitude=36.1699,longitude=-115.1398,
               timezone="America/Los_Angeles",elevation_ft=2000)
        f=History(history).features(t)
        self.assertEqual(f["home_rest_hours"],24)
        self.assertEqual(f["home_back_to_back"],1)
        self.assertEqual(f["home_games_prior_5d"],2)
        self.assertEqual(f["home_three_in_five_including_target"],1)
        self.assertEqual(f["home_previous_ot"],1)
        self.assertEqual(f["home_prior_road_streak"],2)
        self.assertEqual(f["rest_hours_home_minus_away"],-96)
        self.assertGreater(f["home_venue_to_venue_miles"],2000)
        self.assertEqual(f["home_venue_offset_change_hours"],-3)
        self.assertEqual(f["home_elevation_change_ft"],1970)

    def test_asof_excludes_future_and_unavailable_finals(self):
        h=History([
            game(1,"2026-11-26T23:00:00Z",1,3,status="final",final_observed_utc="2026-11-27T02:00:00Z"),
            game(2,"2026-11-28T13:00:00Z",1,4,status="final",final_observed_utc="2026-11-28T17:00:00Z"),
            game(5,"2026-11-29T23:00:00Z",1,4,status="final",final_observed_utc="2026-11-30T02:00:00Z"),
        ])
        t=game(4,"2026-11-28T23:00:00Z",1,2,observed_utc="2026-11-28T16:00:00Z")
        f=h.features(t)
        self.assertEqual(f["home_prior_verified_games"],1)
        self.assertEqual(f["home_prior_unresolved_games"],1)
        self.assertIsNone(f["home_rest_hours"])
        self.assertIsNone(f["home_games_prior_3d"])
        self.assertIsNone(f["home_venue_to_venue_miles"])
        self.assertIsNone(f["away_rest_hours"])

    def test_neutral_and_unknown_venue(self):
        h=History([game(1,"2026-11-27T23:00:00Z",3,1,status="final",final_observed_utc="2026-11-28T02:00:00Z",
                        venue_verified=True,venue_type="neutral",latitude=40,longitude=-74,timezone="America/New_York")])
        f=h.features(game(2,"2026-11-28T23:00:00Z",1,2,observed_utc="2026-11-28T16:00:00Z",
                          venue_verified=False,latitude=36,longitude=-115,timezone="America/Los_Angeles"))
        self.assertEqual(f["home_prior_road_streak"],0)
        self.assertIsNone(f["home_venue_to_venue_miles"])

    def test_reject_bad_identity_or_posttip(self):
        g=game(1,"2026-11-27T23:00:00Z",1,3)
        with self.assertRaises(ValueError):
            History([g,g])
        with self.assertRaises(ValueError):
            History([]).features(game(2,"2026-11-28T23:00:00Z",1,2,observed_utc="2026-11-28T23:00:00Z"))


if __name__=="__main__":
    unittest.main()

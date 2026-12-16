"""Sub2API-compatible check-in protocol tests."""

import unittest
from unittest.mock import MagicMock, patch

import requests

from checkin import sub2api
from main import format_notification
from tests.live_helpers import run_configured_service


def json_response(body, status=200):
    response = MagicMock()
    response.status_code = status
    response.json.return_value = body
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status}")
    return response


class Sub2ApiTests(unittest.TestCase):
    """Verify login, status checks, and safe duplicate handling."""

    def setUp(self):
        self.session = MagicMock()
        self.session_factory = patch("checkin.sub2api.requests.Session")
        self.session_class = self.session_factory.start()
        self.addCleanup(self.session_factory.stop)
        self.session_class.return_value.__enter__.return_value = self.session
        self.session_class.return_value.__exit__.return_value = False

    def test_login_status_and_checkin_use_sub2api_redeem_protocol(self):
        self.session.post.side_effect = [
            json_response({"code": 0, "data": {"access_token": "access-token"}}),
            json_response({"code": 0, "data": {"reward": "12.5000", "consecutive_days": 2}}),
        ]
        self.session.get.side_effect = [
            json_response({"code": 0, "data": {"enabled": True, "checked_in": False}}),
            json_response({"code": 0, "data": {"balance": "631.15828309"}}),
        ]

        result = sub2api.checkin("https://apifuli.com/", "user@example.com", "password")

        self.assertTrue(result["success"])
        self.assertEqual(
            result["message"],
            "签到成功，奖励 12.5 元，连续签到 2 天，当前余额 631.16 元",
        )
        notification = format_notification(
            {
                "Sub2API": {
                    "total": 1,
                    "success": 1,
                    "failed": 0,
                    "details": [{**result, "username": "账号1"}],
                }
            }
        )
        self.assertIn("当前余额 631.16 元", notification)
        login_call = self.session.post.call_args_list[0]
        self.assertEqual(login_call.args[0], "https://apifuli.com/api/v1/auth/login")
        self.assertEqual(login_call.kwargs["json"], {"email": "user@example.com", "password": "password"})
        status_call = self.session.get.call_args_list[0]
        self.assertEqual(status_call.args[0], "https://apifuli.com/api/v1/redeem/checkin")
        self.assertEqual(status_call.kwargs["params"]["timezone"], "Asia/Shanghai")
        balance_call = self.session.get.call_args_list[1]
        self.assertEqual(balance_call.args[0], "https://apifuli.com/api/v1/auth/me")
        self.assertEqual(balance_call.kwargs["params"], {"timezone": "Asia/Shanghai"})
        checkin_call = self.session.post.call_args_list[1]
        self.assertEqual(checkin_call.args[0], "https://apifuli.com/api/v1/redeem/checkin")
        self.assertEqual(checkin_call.kwargs["json"], {})
        self.assertEqual(checkin_call.kwargs["headers"]["Authorization"], "Bearer access-token")

    def test_already_checked_status_skips_posting_a_second_checkin(self):
        self.session.post.return_value = json_response(
            {"code": 0, "data": {"access_token": "access-token"}}
        )
        self.session.get.side_effect = [
            json_response(
                {
                    "code": 0,
                    "data": {
                        "enabled": True,
                        "checked_in": True,
                        "reward": 60,
                        "consecutive_days": 5,
                    },
                }
            ),
            json_response({"code": 0, "data": {"balance": 631.15}}),
        ]

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "password")

        self.assertTrue(result["success"])
        self.assertEqual(
            result["message"],
            "今日已签到，奖励 60 元，连续签到 5 天，当前余额 631.15 元",
        )
        self.session.post.assert_called_once()

    def test_login_challenge_is_not_retried(self):
        self.session.post.return_value = json_response(
            {"code": 400, "message": "Turnstile verification required"},
            status=400,
        )

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "password")

        self.assertFalse(result["success"])
        self.assertFalse(result["retryable"])
        self.assertIn("验证码", result["message"])
        self.session.get.assert_not_called()

    def test_invalid_credentials_are_not_retried(self):
        response = json_response({"code": 401, "message": "invalid email or password"})
        response.status_code = 401
        self.session.post.return_value = response

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "wrong")

        self.assertFalse(result["success"])
        self.assertFalse(result["retryable"])
        self.assertNotIn("wrong", result["message"])
        self.session.get.assert_not_called()

    def test_status_without_checked_in_flag_is_rejected_before_post(self):
        self.session.post.return_value = json_response(
            {"code": 0, "data": {"access_token": "access-token"}}
        )
        self.session.get.return_value = json_response({"code": 0, "data": {"enabled": True}})

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "password")

        self.assertFalse(result["success"])
        self.assertFalse(result["retryable"])
        self.session.post.assert_called_once()

    def test_duplicate_response_from_checkin_is_success(self):
        self.session.post.side_effect = [
            json_response({"code": 0, "data": {"access_token": "access-token"}}),
            json_response(
                {"code": "CHECKIN_ALREADY_DONE", "message": "Already checked in"},
                status=409,
            ),
        ]
        self.session.get.side_effect = [
            json_response({"code": 0, "data": {"enabled": True, "checked_in": False}}),
            json_response({"code": 0, "data": {"balance": 100}}),
        ]

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "password")

        self.assertTrue(result["success"])
        self.assertEqual(result["message"], "今日已签到，当前余额 100.00 元")

    def test_unrelated_conflict_response_is_not_reported_as_already_checked(self):
        self.session.post.side_effect = [
            json_response({"code": 0, "data": {"access_token": "access-token"}}),
            json_response({"code": 0, "data": {}}, status=409),
        ]
        self.session.get.return_value = json_response(
            {"code": 0, "data": {"enabled": True, "checked_in": False}}
        )

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "password")

        self.assertFalse(result["success"])
        self.assertEqual(result["message"], "Sub2API 签到请求失败")

    def test_invalid_url_fails_without_network_request(self):
        result = sub2api.checkin("not-a-url", "user@example.com", "password")

        self.assertFalse(result["success"])
        self.assertFalse(result["retryable"])
        self.session_class.assert_not_called()

    def test_network_error_is_retryable(self):
        self.session.post.side_effect = requests.ConnectionError("offline")

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "password")

        self.assertFalse(result["success"])
        self.assertNotIn("retryable", result)

    def test_checkin_server_error_is_retryable(self):
        checkin_error = json_response({"code": 500, "message": "temporarily unavailable"}, status=503)
        self.session.post.side_effect = [
            json_response({"code": 0, "data": {"access_token": "access-token"}}),
            checkin_error,
        ]
        self.session.get.return_value = json_response(
            {"code": 0, "data": {"enabled": True, "checked_in": False}}
        )

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "password")

        self.assertFalse(result["success"])
        self.assertNotIn("retryable", result)

    def test_balance_lookup_failure_does_not_undo_successful_checkin(self):
        self.session.post.side_effect = [
            json_response({"code": 0, "data": {"access_token": "access-token"}}),
            json_response({"code": 0, "data": {"reward": 60, "consecutive_days": 5}}),
        ]
        self.session.get.side_effect = [
            json_response({"code": 0, "data": {"enabled": True, "checked_in": False}}),
            requests.Timeout("balance endpoint timed out"),
        ]

        result = sub2api.checkin("https://apifuli.com", "user@example.com", "password")

        self.assertTrue(result["success"])
        self.assertEqual(result["message"], "签到成功，奖励 60 元，连续签到 5 天")


if __name__ == "__main__":
    raise SystemExit(run_configured_service(sub2api))

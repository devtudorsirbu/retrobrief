import unittest

from retrobrief.redact import redact


class RedactTest(unittest.TestCase):
    def test_removes_api_keys(self):
        out = redact("token=sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789 done")
        self.assertNotIn("abcdefghijklmnop", out)
        self.assertIn("[REDACTED]", out)
        self.assertIn("done", out)

    def test_removes_github_and_aws_keys(self):
        out = redact("ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 AKIAABCDEFGHIJKLMNOP")
        self.assertNotIn("ghp_ABCD", out)
        self.assertNotIn("AKIAABCD", out)

    def test_removes_bearer_tokens(self):
        out = redact("Authorization: Bearer abc.def.ghi123456789")
        self.assertNotIn("abc.def.ghi123456789", out)

    def test_removes_secret_assignments(self):
        out = redact("GLM_API_KEY=12345abcdef.xyz\npassword: hunter2hunter2")
        self.assertNotIn("12345abcdef", out)
        self.assertNotIn("hunter2hunter2", out)
        self.assertIn("GLM_API_KEY=", out)

    def test_removes_emails(self):
        self.assertEqual(redact("mail me at someone@example.com"), "mail me at [EMAIL]")

    def test_removes_private_key_blocks(self):
        text = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----"
        self.assertEqual(redact(text), "[REDACTED PRIVATE KEY]")

    def test_leaves_plain_text_alone(self):
        text = "Run npm test and fix the login handler."
        self.assertEqual(redact(text), text)

    def test_removes_json_style_secrets(self):
        out = redact('{"apiKey": "abcd1234efgh", "name": "app"}')
        self.assertNotIn("abcd1234efgh", out)
        self.assertIn('"name": "app"', out)

    def test_removes_quoted_values_with_spaces(self):
        out = redact('password = "correct horse battery"')
        self.assertNotIn("horse", out)

    def test_removes_url_credentials(self):
        out = redact("postgres://admin:hunter22@localhost:5432/db")
        self.assertNotIn("hunter22", out)
        self.assertIn("localhost:5432/db", out)

    def test_removes_basic_auth_and_mysql_passwords(self):
        out = redact("Authorization: Basic dXNlcjpwYXNzd29yZA== ; mysql -u root -pSECRET123 db")
        self.assertNotIn("dXNlcjpwYXNzd29yZA", out)
        self.assertNotIn("SECRET123", out)

    def test_removes_more_token_formats(self):
        text = (
            "sk_live_abcdefghijklmnop1234 npm_abcdefghijklmnopqrstuvwxyz0123456789 "
            "hf_abcdefghijklmnopqrstuvwxyz012345 "
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N"
        )
        out = redact(text)
        for leaked in ("sk_live_abc", "npm_abc", "hf_abc", "eyJhbGci"):
            self.assertNotIn(leaked, out)

    def test_removes_private_keys_cut_off_before_the_end(self):
        out = redact("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk")
        self.assertNotIn("b3BlbnNzaC1rZXk", out)

    def test_leaves_common_commands_alone(self):
        text = "mkdir -p src/app && git log -p && find . -print"
        self.assertEqual(redact(text), text)


if __name__ == "__main__":
    unittest.main()

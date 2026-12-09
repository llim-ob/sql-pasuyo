import unittest

import auto


class TaskParsingTests(unittest.TestCase):
    def test_plural_replace_blobs_with_dated_file_lines(self):
        task = auto.extract_task(
            "123",
            {
                "name": "Replace blobs - Check Status",
                "description": (
                    "2813962 - 11/13/2026\n"
                    "&\n"
                    "2813964 - 10/30/2026"
                ),
            },
        )

        analysis = auto.analyze_task_hardcoded(task)

        self.assertEqual(task["file_ids"], ["2813962", "2813964"])
        self.assertEqual(analysis["operation"], "reload")
        self.assertEqual(analysis["request_details"], "For Reload / BLOB Update")


if __name__ == "__main__":
    unittest.main()

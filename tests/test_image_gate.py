import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "check_image", Path(__file__).resolve().parents[1] / "tools/check_image.py"
)
check_image = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_image)


class ImageGate(unittest.TestCase):
    def report(self, *findings):
        return {
            "Metadata": {"OS": {"Family": "debian"}},
            "Results": [
                {"Class": "os-pkgs", "Packages": [{"Name": name} for name in sorted(check_image.EXPECTED_OS)]},
                {"Class": "lang-pkgs", "Packages": [{"Name": name} for name in sorted(check_image.EXPECTED_NPM)],
                 "Vulnerabilities": findings},
            ],
        }

    def test_blocks_critical_and_fixable_high(self):
        def finding(ident, severity, fixed=""):
            return {"Severity": severity, "VulnerabilityID": ident,
                    "PkgName": "example", "InstalledVersion": "1", "FixedVersion": fixed}
        critical = finding("CRITICAL-EXAMPLE", "CRITICAL")
        high = finding("FIXABLE-EXAMPLE", "HIGH", "2")
        advisory = finding("UNFIXED-EXAMPLE", "HIGH")
        blocking, informational = check_image.evaluate(self.report(critical, high, high, advisory))
        self.assertEqual([x[1] for x in blocking], ["CRITICAL-EXAMPLE", "FIXABLE-EXAMPLE"])
        self.assertEqual([x[1] for x in informational], ["UNFIXED-EXAMPLE"])

    def test_rejects_partial_scan(self):
        report = self.report()
        # Finding npm itself cannot stand in for the app's dependency inventory.
        report["Results"][1]["Packages"] = [{"Name": "npm"}]
        with self.assertRaises(ValueError):
            check_image.evaluate(report)


if __name__ == "__main__":
    unittest.main()

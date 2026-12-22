# SPDX-License-Identifier: GPL-2.0-only
"""Packaging rules that only show up on a first install or at boot."""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INIT = os.path.join(REPO, "files/etc/init.d")


def read(path):
    with open(os.path.join(REPO, path), encoding="utf-8") as f:
        return f.read()


class TestBootOrder(unittest.TestCase):
    def test_priorities_are_two_digits(self):
        # rc.d runs in name order: "S9name" sorts after "S99name".
        for name in sorted(os.listdir(INIT)):
            for key, val in re.findall(r"^(START|STOP)=(.*)$",
                                       read(f"files/etc/init.d/{name}"), re.M):
                self.assertRegex(val, r"^\d\d$", f"{name}: {key}={val}")

    def test_cleaner_runs_before_everything_that_logs(self):
        start = re.search(r"^START=(\S+)", read("files/etc/init.d/norypt-ghost-clean"), re.M)
        links = ["S10gl-ngx-session", "S10wlan-ctrl.init", "S11ipacm.init",
                 "S23gl_cellular_manager", "S60gl-tertf", "S99gl_clients",
                 "S99gl_check_crash"]
        cleaner = f"S{start.group(1)}norypt-ghost-clean"
        self.assertEqual(sorted(links + [cleaner])[0], cleaner)


class TestBothBuildsAgree(unittest.TestCase):
    def test_version(self):
        self.assertEqual(re.search(r"^PKG_VERSION=(.+)$", read("build-ipk.sh"), re.M).group(1),
                         re.search(r"^PKG_VERSION:=(.+)$", read("Makefile"), re.M).group(1))

    def test_supported_firmware(self):
        pat = r"^\s*((?:\d+\.\d+\.\d+\|?)+)\)"
        script = re.search(pat, read("build-ipk.sh"), re.M).group(1)
        self.assertEqual(script, re.search(pat, read("Makefile"), re.M).group(1))
        for version in script.split("|"):
            self.assertIn(version, read("README.md"))


class TestFirstInstall(unittest.TestCase):
    """Run the real code with a stand-in `uci` that, like the real one, cannot
    create a missing config file."""

    UCI = """#!/bin/sh
f="$NG_CFG"
while :; do case "$1" in -q) shift ;; -c) shift 2 ;; *) break ;; esac; done
[ -f "$f" ] || { echo "uci: Entry not found" >&2; exit 1; }
case "$1" in
    get) v="$(sed -n "s/^$2=//p" "$f" | tail -n1)"; [ -n "$v" ] && echo "$v" ;;
    set) echo "$2" >> "$f" ;;
esac
"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.cfg = os.path.join(self.tmp, "norypt-ghost")
        uci = os.path.join(self.tmp, "uci")
        with open(uci, "w", encoding="utf-8") as f:
            f.write(self.UCI)
        os.chmod(uci, 0o755)
        self.env = dict(os.environ, NG_CFG=self.cfg, PATH=self.tmp + ":" + os.environ["PATH"])

    def sh(self, script):
        return subprocess.run(["sh", "-c", script], env=self.env, text=True,
                              capture_output=True, check=False)

    def test_install_creates_the_settings_file(self):
        body = re.search(r"^    install\)\n(.*?)^        # Weekly SMS", read("files/usr/bin/norypt-ghost"),
                         re.S | re.M).group(1)
        body = body.replace("/etc/config/norypt-ghost", self.cfg)
        body = body.replace("/etc/rc.d/", self.tmp + "/")
        res = self.sh(body)
        self.assertEqual(res.stderr, "")
        self.assertEqual(stat.S_IMODE(os.stat(self.cfg).st_mode), 0o600)
        with open(self.cfg, encoding="utf-8") as f:
            self.assertIn("norypt-ghost.options.randomize_on_boot=0", f.read())

    def boot_rotates(self):
        fn = re.search(r"^_boot_rotation_on\(\) \{.*?^\}", read("files/lib/norypt-ghost/functions.sh"),
                       re.S | re.M).group(0)
        return self.sh(fn + "\n_boot_rotation_on").returncode == 0

    def test_boot_rotation_is_opt_in(self):
        self.assertFalse(self.boot_rotates(), "no settings file")
        for value, expected in (("", False), ("0", False), ("1", True)):
            with open(self.cfg, "w", encoding="utf-8") as f:
                f.write(f"norypt-ghost.options.randomize_on_boot={value}\n")
            self.assertEqual(self.boot_rotates(), expected, f"value {value!r}")
        self.assertIn("_boot_rotation_on || return 0", read("files/etc/init.d/norypt-ghost-wireless"))


class TestRatLock(unittest.TestCase):
    """GL's cellular manager re-sends network_mode from slot_map.json at every
    start, so the 2G/3G block only survives a reboot if that file says so."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.map = os.path.join(self.tmp, "slot_map.json")

    def fn(self, name):
        return re.search(rf"^{name}\(\) \{{.*?^\}}", read("files/lib/norypt-ghost/functions.sh"),
                         re.S | re.M).group(0)

    def persist(self, content, lock):
        with open(self.map, "w", encoding="utf-8") as f:
            f.write(content)
        script = (f"_SLOT_MAP={self.map}\n_opt_enabled() {{ {'true' if lock else 'false'}; }}\n"
                  + self.fn("RAT_LOCK_PERSIST") + "\nRAT_LOCK_PERSIST")
        subprocess.run(["sh", "-c", script], check=True)
        with open(self.map, encoding="utf-8") as f:
            return f.read()

    def test_persist(self):
        doc = '{"s1": {"network_mode": "%s", "band": {"mode": "AUTO"}}, "s2": {"network_mode": "%s"}}'
        locked = doc % ("LTE:NR5G", "LTE:NR5G")
        self.assertEqual(self.persist(doc % ("AUTO", "AUTO"), True), locked)
        self.assertEqual(self.persist(locked, True), locked)
        self.assertEqual(self.persist(doc % ("LTE", "NR5G"), True), doc % ("LTE", "NR5G"))
        self.assertEqual(self.persist(locked, False), doc % ("AUTO", "AUTO"))
        self.assertEqual(self.persist(doc % ("LTE", "AUTO"), False), doc % ("LTE", "AUTO"))

    def test_safe_modes(self):
        for mode, safe in (("LTE", True), ("NR5G", True), ("LTE:NR5G", True), ("NR5G:LTE", True),
                           ("AUTO", False), ("", False), ("WCDMA", False), ("LTE:NR5G:WCDMA", False)):
            res = subprocess.run(["sh", "-c", self.fn("_rat_mode_safe") + f'\n_rat_mode_safe "{mode}"'],
                                 check=False)
            self.assertEqual(res.returncode == 0, safe, mode)

    def test_applied_before_the_cellular_manager_starts(self):
        self.assertIn("RAT_LOCK_PERSIST", read("files/etc/init.d/norypt-ghost-clean"))


class TestEsimBlock(unittest.TestCase):
    """gl_cellular_manager runs the init script directly, so a disabled service
    still starts: the block only holds if the script cannot be executed."""

    def test_script_cannot_be_started_while_blocked(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        init, log = os.path.join(tmp, "esim_lpa"), os.path.join(tmp, "calls")
        with open(init, "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\necho "$1" >> {log}\n')
        os.chmod(init, 0o755)
        body = re.search(r"^ESIM_BLOCK\(\) \{.*?^\}", read("files/lib/norypt-ghost/clean.sh"),
                         re.S | re.M).group(0)

        def run(blocked):
            script = (f"_ESIM_INIT={init}\n_opt_enabled() {{ {'true' if blocked else 'false'}; }}\n"
                      f"_esim_running() {{ true; }}\n{body}\nESIM_BLOCK")
            subprocess.run(["sh", "-c", script], check=True)
            with open(log, encoding="utf-8") as f:
                return f.read().split()

        self.assertEqual(run(True), ["disable", "stop"])
        self.assertEqual(os.stat(init).st_mode & 0o111, 0)
        self.assertEqual(run(True), ["disable", "stop"], "second run is a no-op")
        self.assertEqual(run(False), ["disable", "stop", "enable"])
        self.assertEqual(os.stat(init).st_mode & 0o111, 0o111)


if __name__ == "__main__":
    unittest.main()

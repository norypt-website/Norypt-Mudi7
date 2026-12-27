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
    start, so the 2G/3G block only survives a reboot if that file says so.
    Runs the real library and LuCI backend against a stand-in modem."""

    MODEM = """#!/bin/sh
slot=; while [ "$1" != AT ]; do [ "$1" = -U ] && slot=$2; shift; done
f="$NG_DIR/mode$slot"
case "$2" in
    *'"mode_pref",'*) [ -f "$NG_DIR/refuse$slot" ] || echo "${2##*,}" > "$f"; echo OK ;;
    *mode_pref*) echo "+QNWPREFCFG: \\"mode_pref\\",$(cat "$f")" ;;
esac
"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.map, self.cfg = self.path("slot_map.json"), self.path("cfg")
        lib = self.path("lib")
        shutil.copytree(os.path.join(REPO, "files/lib/norypt-ghost"), lib)
        self.backend = self.path("backend")
        shutil.copy(os.path.join(REPO, "files/usr/libexec/norypt-ghost"), self.backend)
        for name in [self.backend] + [os.path.join(lib, n) for n in os.listdir(lib)]:
            with open(name, encoding="utf-8") as f:
                text = f.read()
            self.write(name, text.replace("/lib/norypt-ghost/", lib + "/")
                       .replace("/etc/config/cellular/slot_map.json", self.map))
        self.functions = os.path.join(lib, "functions.sh")
        for name, text in (("uci", TestFirstInstall.UCI), ("gl_modem", self.MODEM), ("logger", "#!/bin/sh\n")):
            self.write(self.path(name), text)
            os.chmod(self.path(name), 0o755)
        self.env = dict(os.environ, NG_DIR=self.tmp, NG_CFG=self.cfg, PATH=self.tmp + ":" + os.environ["PATH"])
        self.state("AUTO", "AUTO", "AUTO")

    def path(self, name):
        return os.path.join(self.tmp, name)

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def state(self, modem, slot1, slot2, option="1", modem2=None):
        self.write(self.path("mode1"), modem + "\n")
        self.write(self.path("mode2"), (modem if modem2 is None else modem2) + "\n")
        self.write(self.map, '{"s1": {"network_mode": "%s", "band": {"mode": "AUTO"}}, '
                             '"s2": {"network_mode": "%s"}}' % (slot1, slot2))
        self.write(self.cfg, f"norypt-ghost.options=x\nnorypt-ghost.options.rat_lock={option}\n")

    def result(self):
        modes = []
        for slot in "12":
            with open(self.path("mode" + slot), encoding="utf-8") as m:
                modes.append(m.read().strip())
        self.assertEqual(modes[0], modes[1], "SIM slots differ")
        with open(self.map, encoding="utf-8") as f:
            text = f.read()
            self.assertIn('"band": {"mode": "AUTO"}', text, "unrelated setting touched")
            return modes[:1] + re.findall(r'"network_mode": "([^"]*)"', text)

    def call(self, code):
        return subprocess.run(["sh", "-c", f". {self.functions}\n{code}"], env=self.env,
                              capture_output=True, text=True, check=False).returncode

    def luci(self, value):
        return subprocess.run(["sh", self.backend, f"set:rat_lock={value}"], env=self.env,
                              capture_output=True, text=True, check=False)

    def test_every_unsafe_mode_is_replaced(self):
        for bad in ("AUTO", "", "WCDMA", "LTE:NR5G:WCDMA", "GSM"):
            self.state("AUTO", bad, "LTE")
            self.assertNotEqual(self.call("_slot_modes_safe"), 0, bad)
            self.assertEqual(self.call("RAT_LOCK_APPLY"), 0)
            self.assertEqual(self.result(), ["LTE:NR5G", "LTE:NR5G", "LTE"], bad)
            self.assertEqual(self.call("_slot_modes_safe"), 0)

    def test_narrower_choices_are_kept(self):
        self.state("NR5G", "NR5G", "LTE")
        self.assertEqual(self.call("RAT_LOCK_APPLY"), 0)
        self.assertEqual(self.result(), ["NR5G", "NR5G", "LTE"])

    def test_option_off_never_loosens_by_itself(self):
        self.state("LTE:NR5G", "LTE:NR5G", "LTE", option="0")
        self.call("RAT_LOCK_PERSIST; RAT_LOCK_APPLY")
        self.assertEqual(self.result(), ["LTE:NR5G", "LTE:NR5G", "LTE"])
        self.assertEqual(self.luci(0).returncode, 0)   # already off: no change
        self.assertEqual(self.result(), ["LTE:NR5G", "LTE:NR5G", "LTE"])

    def test_luci_switch(self):
        self.assertIn("saved", self.luci(1).stdout)
        self.assertEqual(self.result(), ["LTE:NR5G"] * 3)
        self.assertIn("saved", self.luci(0).stdout)
        self.assertEqual(self.result(), ["AUTO"] * 3)

    def test_luci_reports_a_refused_lock(self):
        for slot in "12":   # one refusing slot is enough
            self.state("AUTO", "AUTO", "AUTO")
            self.write(self.path("refuse" + slot), "")
            res = self.luci(1)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("NOT active", res.stdout)
            self.assertNotIn("saved", res.stdout)
            os.remove(self.path("refuse" + slot))

    def test_second_slot_is_locked_too(self):
        self.state("LTE:NR5G", "LTE:NR5G", "LTE:NR5G", modem2="AUTO")
        self.assertEqual(self.call("RAT_LOCK_APPLY"), 0)
        self.assertEqual(self.result(), ["LTE:NR5G"] * 3)
        self.state("LTE:NR5G", "LTE:NR5G", "LTE:NR5G", modem2="AUTO")
        self.guard()
        self.assertEqual(self.result(), ["LTE:NR5G"] * 3)

    def guard(self):
        """Run the guard service's loop for a moment."""
        with self.assertRaises(subprocess.TimeoutExpired):   # it must keep running
            subprocess.run(["sh", "-c", f". {self.functions}\nRAT_LOCK_GUARD"], env=self.env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1, check=False)

    def test_guard_locks_a_modem_that_starts_in_auto(self):
        self.state("AUTO", "LTE:NR5G", "LTE:NR5G")
        self.guard()
        self.assertEqual(self.result(), ["LTE:NR5G"] * 3)

    def test_guard_respects_the_option(self):
        self.state("AUTO", "AUTO", "AUTO", option="0")
        self.guard()
        self.assertEqual(self.result(), ["AUTO"] * 3)

    def test_guard_waits_for_a_silent_modem(self):
        self.state("", "LTE:NR5G", "LTE")
        self.guard()
        self.assertEqual(self.result(), ["", "LTE:NR5G", "LTE"])

    def test_both_builds_ship_and_start_the_guard(self):
        for build in ("build-ipk.sh", "Makefile"):
            text = read(build)
            self.assertRegex(text, r"files/etc/init\.d/norypt-ghost-rat")
            for action in ("enable", "restart", "stop", "disable"):
                self.assertIn(f"/etc/init.d/norypt-ghost-rat {action}", text, build)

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

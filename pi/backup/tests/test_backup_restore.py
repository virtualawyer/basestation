"""End-to-end tests for basestation-backup / basestation-restore / basestation-clone-image.

Run in the Debian trixie container (tests/run-in-docker.sh): the scripts are run for real
against fake source and target trees; systemctl and the Mesher API are faked.
"""
import hashlib
import http.server
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest

HERE = pathlib.Path(__file__).resolve().parent
BIN = HERE.parent
BACKUP, RESTORE, CLONE = BIN / "basestation-backup", BIN / "basestation-restore", BIN / "basestation-clone-image"
VENV_PY = "/opt/mesher/venv/bin/python"


def sh(*args, env=None, check=True, input=None):
    e = dict(os.environ, **(env or {}))
    r = subprocess.run([str(a) for a in args], env=e, input=input, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"{args[0]} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
    return r


def new_identity(path):
    """A real Reticulum identity file; returns its LXMF delivery address."""
    return sh(VENV_PY, "-c", (
        "import sys, RNS; i = RNS.Identity(); i.to_file(sys.argv[1]);"
        "print(RNS.Destination.hash(i, 'lxmf', 'delivery').hex())"), path).stdout.strip()


def tree_digest(root):
    h = hashlib.sha256()
    for p in sorted(pathlib.Path(root).rglob("*")):
        st = p.lstat()
        h.update(f"{p.relative_to(root)} {st.st_mode} {st.st_uid}".encode())
        if p.is_file() and not p.is_symlink():
            h.update(p.read_bytes())
    return h.hexdigest()


def write(root, rel, text="", mode=0o644, owner=None):
    p = pathlib.Path(root, rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    p.chmod(mode)
    if owner:
        shutil.chown(p, *owner)
    return p


def make_source(root):
    """A fake BaseStation tree with the real layout; returns its LXMF address."""
    m = pathlib.Path(root, "var/lib/mesher")
    (m / ".reticulum/storage").mkdir(parents=True)
    addr = new_identity(m / "identity")
    new_identity(m / ".reticulum/storage/transport_identity")
    write(root, "var/lib/mesher/config.toml", '[identity]\ndisplay_name = "BaseStation Pi"\n', 0o600)
    write(root, "var/lib/mesher/.reticulum/config", "[reticulum]\n  enable_transport = Yes\n", 0o640)
    write(root, "var/lib/mesher/extensions/location.py", "# ext\n")
    write(root, "var/lib/mesher/extensions/__pycache__/location.cpython-313.pyc", "junk")
    write(root, "var/lib/mesher/nomad.key", "k" * 64, 0o600)
    db = sqlite3.connect(m / "mesher.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, body TEXT)")
    db.executemany("INSERT INTO messages (body) VALUES (?)", [(f"m{i}",) for i in range(50)])
    db.commit()
    db.close()
    write(root, "etc/mesher/mesher.env", "MESHER_API_KEY=testkey\n", 0o640)
    write(root, "etc/basestation/console.json", '{"password_sha256": "x", "salt": "y"}', 0o600)
    write(root, "etc/cloudflared/config.yml", "tunnel: t\n")
    write(root, "etc/cloudflared/t.json", '{"secret": 1}', 0o600)
    write(root, "root/.cloudflared/cert.pem", "cert", 0o600)
    write(root, "etc/NetworkManager/system-connections/HomeWiFi_2.4.nmconnection", "[connection]\nid=HomeWiFi_2.4\n", 0o600)
    write(root, "etc/NetworkManager/system-connections/BaseStation-Admin.nmconnection", "[connection]\nid=BaseStation-Admin\n", 0o600)
    write(root, "etc/netplan/90-NM-old.yaml", 'network:\n  ethernets:\n    NM-old:\n      match:\n        name: "eth0"\n', 0o600)
    write(root, "var/lib/basestation/beacons.csv", "time,lat,lon\n")
    write(root, "srv/local/manuals/clients/index.html", "<p>kit</p>")
    write(root, "srv/media/Tracks/20261025-1200_walk.kml", "<kml/>")
    write(root, "etc/systemd/system/rnsd.service", "[Unit]\nDescription=old rnsd\n")
    write(root, "etc/udev/rules.d/99-rnode.rules", "# rnode\n")
    write(root, "usr/local/sbin/basestation-admin-wifi", "#!/bin/sh\n", 0o755)
    write(root, "etc/hostname", "basestation\n")
    write(root, "etc/ssh/ssh_host_ed25519_key", "PRIVATE HOST KEY", 0o600)
    write(root, "etc/ssh/ssh_host_ed25519_key.pub", "ssh-ed25519 AAAA host")
    write(root, "opt/basestation-console/console.py", 'VERSION = "0.9.0"\n')
    for p in ("var/lib/mesher", "var/lib/basestation"):
        for q in [pathlib.Path(root, p), *pathlib.Path(root, p).rglob("*")]:
            os.lchown(q, 999, 985)
    return addr


class Bench(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.src, self.out, self.tgt = self.tmp / "src", self.tmp / "out", self.tmp / "tgt"
        self.src.mkdir()
        self.addr = make_source(self.src)
        self.key = self.tmp / "key"
        sh("age-keygen", "-o", self.key)
        self.recipient = self.tmp / "recipient.txt"
        self.recipient.write_text(sh("age-keygen", "-y", self.key).stdout)
        self.env = {"BACKUP_SRC_ROOT": str(self.src), "BACKUP_OUT": str(self.out),
                    "BACKUP_RECIPIENT": str(self.recipient), "BASESTATION_BACKUP_CONF": "/nonexistent"}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def backup(self, **env):
        r = sh(BACKUP, "--no-usb", env={**self.env, **env})
        archives = sorted(self.out.glob("basestation-*.tar.zst.age"))
        self.assertTrue(archives, r.stdout)
        return archives[-1], r

    def restore(self, archive, *args, check=True, env=None):
        return sh(RESTORE, "-i", self.key, "--expect", self.addr, *args, archive, check=check, env=env)

    def unpack(self, archive):
        d = self.tmp / "unpacked"
        d.mkdir()
        sh("sh", "-c", f"age -d -i {self.key} {archive} | zstd -dcq | tar -x -C {d}")
        return d


class BackupTests(Bench):
    def test_archive_contents_and_manifest(self):
        archive, r = self.backup()
        self.assertIn(f"lxmf {self.addr}", r.stdout)
        sh("sh", "-c", f"cd {self.out} && sha256sum -c {archive.name}.sha256")
        last = json.loads((self.out / "last.json").read_text())
        self.assertEqual(last["archive"], archive.name)
        self.assertEqual(last["lxmf_address"], self.addr)
        d = self.unpack(archive)
        mf = dict(l.split("=", 1) for l in (d / "MANIFEST.txt").read_text().splitlines())
        self.assertEqual(mf["lxmf_address"], self.addr)
        self.assertEqual(mf["rns"], "1.5.7")
        self.assertEqual(mf["console"], "0.9.0")
        self.assertIn("etc/default/gpsd", mf["missing"])
        root = d / "root"
        for rel in ("var/lib/mesher/identity", "var/lib/mesher/.reticulum/storage/transport_identity",
                    "etc/cloudflared/t.json", "root/.cloudflared/cert.pem", "srv/media/Tracks/20261025-1200_walk.kml",
                    "etc/NetworkManager/system-connections/BaseStation-Admin.nmconnection", "etc/systemd/system/rnsd.service"):
            self.assertTrue((root / rel).is_file(), rel)
        self.assertEqual((root / "var/lib/mesher/identity").read_bytes(), (self.src / "var/lib/mesher/identity").read_bytes())
        self.assertFalse(list(root.rglob("__pycache__")))
        self.assertFalse(list(root.rglob("*.db-wal")))
        self.assertEqual((root / "var/lib/mesher/identity").stat().st_uid, 999)
        self.assertEqual((root / "etc/cloudflared/t.json").stat().st_mode & 0o777, 0o600)
        sh("sh", "-c", f"cd {root} && sha256sum -c --quiet ../SHA256SUMS")

    def test_sqlite_online_copy_sees_uncheckpointed_writes(self):
        live = sqlite3.connect(self.src / "var/lib/mesher/mesher.db")
        live.execute("PRAGMA wal_autocheckpoint=0")
        live.executemany("INSERT INTO messages (body) VALUES (?)", [("late",)] * 7)
        live.commit()  # in the WAL only, connection still open (Mesher running)
        self.assertTrue((self.src / "var/lib/mesher/mesher.db-wal").stat().st_size > 0)
        archive, r = self.backup()
        live.close()
        self.assertIn("integrity ok", r.stdout)
        db = sqlite3.connect(self.unpack(archive) / "root/var/lib/mesher/mesher.db")
        self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 57)
        self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")

    def test_keeps_newest_n(self):
        for _ in range(3):
            self.backup(BACKUP_SRC_ROOT=str(self.src))
            sh("sleep", "1.1")
        conf = self.tmp / "conf"
        conf.write_text("KEEP=2\n")
        self.backup(BASESTATION_BACKUP_CONF=str(conf))
        self.assertEqual(len(list(self.out.glob("*.tar.zst.age"))), 2)
        self.assertEqual(len(list(self.out.glob("*.sha256"))), 2)

    def test_refuses_without_recipient(self):
        r = sh(BACKUP, "--no-usb", env={**self.env, "BACKUP_RECIPIENT": str(self.tmp / "none")}, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no recipient key", r.stderr)


class RestoreTests(Bench):
    def fresh_target(self):
        """What provisioning leaves: a NEW identity, a stale WAL, an extra Wi-Fi profile, newer units."""
        t = self.tgt
        (t / "var/lib/mesher").mkdir(parents=True)
        self.fresh_addr = new_identity(t / "var/lib/mesher/identity")
        write(t, "var/lib/mesher/mesher.db", "fresh db")
        write(t, "var/lib/mesher/mesher.db-wal", "STALE WAL OF THE FRESH DB")
        write(t, "etc/NetworkManager/system-connections/preconfigured.nmconnection", "[connection]\nid=preconfigured\n", 0o600)
        write(t, "etc/systemd/system/rnsd.service", "[Unit]\nDescription=NEW rnsd from provisioning\n")
        write(t, "etc/netplan/50-cloud-init.yaml", "network:\n  ethernets:\n    eth0:\n      dhcp4: true\n")
        write(t, "etc/mesher/mesher.env", "MESHER_API_KEY=testkey\n")

    def test_dry_run_changes_nothing(self):
        archive, _ = self.backup()
        self.fresh_target()
        before = tree_digest(self.tgt)
        r = self.restore(archive, "--root", self.tgt, "--dry-run")
        self.assertIn("checksums ok", r.stdout)
        self.assertIn(f"LXMF address from the archived identity: {self.addr}", r.stdout)
        self.assertIn("replace  /var/lib/mesher", r.stdout)
        self.assertIn("dry run: nothing changed", r.stdout)
        self.assertEqual(tree_digest(self.tgt), before)

    def test_restore_into_scratch_root(self):
        archive, _ = self.backup()
        self.restore(archive, "--root", self.tgt, "--yes")
        self.assertEqual((self.tgt / "var/lib/mesher/identity").read_bytes(), (self.src / "var/lib/mesher/identity").read_bytes())
        db = sqlite3.connect(self.tgt / "var/lib/mesher/mesher.db")
        self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 50)
        for rel in ("etc/cloudflared/t.json", "root/.cloudflared/cert.pem", "etc/basestation/console.json",
                    "etc/NetworkManager/system-connections/HomeWiFi_2.4.nmconnection", "srv/local/manuals/clients/index.html",
                    "etc/systemd/system/rnsd.service", "usr/local/sbin/basestation-admin-wifi", "etc/netplan/90-NM-old.yaml",
                    "etc/ssh/ssh_host_ed25519_key"):
            self.assertEqual((self.tgt / rel).read_bytes(), (self.src / rel).read_bytes(), rel)
        self.assertEqual((self.tgt / "etc/cloudflared/t.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.tgt / "etc/ssh/ssh_host_ed25519_key").stat().st_mode & 0o777, 0o600)

    def test_restore_over_fresh_install(self):
        archive, _ = self.backup()
        self.fresh_target()
        r = self.restore(archive, "--root", self.tgt, "--yes")
        m = self.tgt / "var/lib/mesher"
        got = sh(VENV_PY, "-c", "import sys,RNS;print(RNS.Destination.hash(RNS.Identity.from_file(sys.argv[1]),'lxmf','delivery').hex())",
                 m / "identity").stdout.strip()
        self.assertEqual(got, self.addr)
        self.assertNotEqual(got, self.fresh_addr)
        self.assertFalse((m / "mesher.db-wal").exists(), "the fresh install's WAL must not survive")
        self.assertTrue((self.tgt / "etc/NetworkManager/system-connections/preconfigured.nmconnection").exists())
        self.assertTrue((self.tgt / "etc/NetworkManager/system-connections/BaseStation-Admin.nmconnection").exists())
        self.assertIn("NEW rnsd", (self.tgt / "etc/systemd/system/rnsd.service").read_text(), "--system missing keeps newer units")
        self.assertTrue((self.tgt / "etc/udev/rules.d/99-rnode.rules").exists(), "missing system files are restored")
        self.assertFalse((self.tgt / "etc/netplan/90-NM-old.yaml").exists(), "no second eth0 netplan profile")
        snaps = list((self.tgt / "var/backups/basestation").glob("pre-restore-*.tgz"))
        self.assertEqual(len(snaps), 1, r.stdout)
        listing = sh("tar", "-tzf", snaps[0]).stdout
        self.assertIn("var/lib/mesher/identity", listing)
        self.assertIn("var/lib/mesher/mesher.db-wal", listing)

    def test_system_all_overwrites(self):
        archive, _ = self.backup()
        self.fresh_target()
        self.restore(archive, "--root", self.tgt, "--yes", "--system", "all")
        self.assertIn("old rnsd", (self.tgt / "etc/systemd/system/rnsd.service").read_text())
        self.assertTrue((self.tgt / "etc/netplan/90-NM-old.yaml").exists())

    def test_wrong_key_touches_nothing(self):
        archive, _ = self.backup()
        self.fresh_target()
        before = tree_digest(self.tgt)
        other = self.tmp / "other"
        sh("age-keygen", "-o", other)
        r = sh(RESTORE, "-i", other, "--root", self.tgt, "--yes", archive, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could not decrypt", r.stderr)
        self.assertEqual(tree_digest(self.tgt), before)

    def test_wrong_expected_address_aborts_before_changes(self):
        archive, _ = self.backup()
        self.fresh_target()
        before = tree_digest(self.tgt)
        r = sh(RESTORE, "-i", self.key, "--root", self.tgt, "--yes", archive, check=False,
               env={"BASESTATION_LXMF": "0f1e2d3c4b5a69788796a5b4c3d2e1f0"})   # pinned address, archive holds another
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("expected 0f1e2d3c4b5a69788796a5b4c3d2e1f0", r.stderr)
        self.assertEqual(tree_digest(self.tgt), before)

    def test_damaged_archive(self):
        archive, _ = self.backup()
        data = bytearray(archive.read_bytes())
        data[len(data) // 2] ^= 0xFF
        archive.write_bytes(bytes(data))
        r = self.restore(archive, "--root", self.tgt, "--yes", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not match", r.stderr)

    def test_tampered_file_inside(self):
        archive, _ = self.backup()
        d = self.unpack(archive)
        (d / "root/etc/mesher/mesher.env").write_text("MESHER_API_KEY=evil\n")
        bad = self.tmp / "bad.tar.zst.age"
        sh("sh", "-c", f"tar -C {d} -c . | zstd -q | age -R {self.recipient} -o {bad}")
        r = self.restore(bad, "--root", self.tgt, "--yes", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("checksums inside the archive do not match", r.stderr)

    def test_owner_names_follow_the_new_pi(self):
        archive, _ = self.backup()
        sh("usermod", "-u", "1234", "mesher")
        sh("groupmod", "-g", "1234", "mesher")
        try:
            self.restore(archive, "--root", self.tgt, "--yes")
            st = (self.tgt / "var/lib/mesher/identity").stat()
            self.assertEqual((st.st_uid, st.st_gid), (1234, 1234))
            self.assertEqual((self.tgt / "etc/mesher").stat().st_gid, 1234)
        finally:
            sh("usermod", "-u", "999", "mesher")
            sh("groupmod", "-g", "985", "mesher")

    def services_run(self, live_addr):
        fake = self.tmp / "bin"
        fake.mkdir()
        log = self.tmp / "systemctl.log"
        (fake / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> {log}\nexit 0\n')
        (fake / "systemctl").chmod(0o755)

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                ok = self.headers.get("Authorization") == "Bearer testkey"
                self.send_response(200 if ok else 401)
                self.end_headers()
                self.wfile.write(json.dumps({"lxmf_address": live_addr}).encode())

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        archive, _ = self.backup()
        env = {"PATH": f"{fake}:{os.environ['PATH']}", "RESTORE_RNSD_SETTLE": "0", "RESTORE_API_WAIT": "5",
               "RESTORE_MESHER_API": f"http://127.0.0.1:{srv.server_port}/api/v1/status"}
        r = self.restore(archive, "--root", self.tgt, "--with-services", "--yes", check=False, env=env)
        srv.shutdown()
        calls = [l.split() for l in log.read_text().splitlines()]
        return r, [c[1] for c in calls if c[0] == "stop"], [c[1] for c in calls if c[0] == "start"]

    def test_service_order_and_live_address(self):
        r, stops, starts = self.services_run(self.addr)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(stops[:2], ["basestation-backup.timer", "cloudflared.service"])
        self.assertLess(stops.index("mesher.service"), stops.index("rnsd.service"))
        self.assertEqual(stops[-1], "rnsd.service")
        core = [u for u in starts if u.endswith(".service")]
        self.assertEqual(core, ["rnsd.service", "mesher.service", "basestation-receiver.service",
                                "basestation-console.service", "cloudflared.service"])
        self.assertIn(f"Mesher is up as {self.addr}", r.stdout)

    def test_live_address_mismatch_fails(self):
        r, _, _ = self.services_run("0" * 32)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Mesher now runs as 00000000", r.stderr)


@unittest.skipUnless(os.environ.get("BENCH_CONTAINER") == "1", "writes to the real /: container only")
class RealRootRestoreTest(Bench):
    """Restore to / itself (empty target prefix), as on the Pi: the throwaway container's own root."""
    def test_restore_to_slash(self):
        archive, _ = self.backup()
        shutil.rmtree("/var/lib/mesher", ignore_errors=True)
        os.makedirs("/var/lib/mesher")
        fresh = new_identity("/var/lib/mesher/identity")
        write("/", "var/lib/mesher/mesher.db-wal", "stale")
        fake = self.tmp / "bin"
        fake.mkdir()
        (fake / "systemctl").write_text("#!/bin/sh\nexit 0\n")
        (fake / "systemctl").chmod(0o755)
        r = self.restore(archive, "--yes", "--no-start", env={"PATH": f"{fake}:{os.environ['PATH']}"})
        self.assertIn("restored /var/lib/mesher", r.stdout)
        got = sh(VENV_PY, "-c", "import RNS;print(RNS.Destination.hash(RNS.Identity.from_file('/var/lib/mesher/identity'),'lxmf','delivery').hex())").stdout.strip()
        self.assertEqual(got, self.addr)
        self.assertNotEqual(got, fresh)
        self.assertFalse(os.path.exists("/var/lib/mesher/mesher.db-wal"))
        self.assertEqual(pathlib.Path("/etc/mesher/mesher.env").read_text(), "MESHER_API_KEY=testkey\n")
        self.assertEqual(os.stat("/etc/mesher/mesher.env").st_mode & 0o777, 0o640)
        self.assertTrue(list(pathlib.Path("/var/backups/basestation").glob("pre-restore-*.tgz")))


@unittest.skipUnless(os.path.exists("/dev/loop-control"), "needs loop devices (docker --privileged)")
class CloneTests(unittest.TestCase):
    def test_image_layout_and_contents(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        try:
            src, boot = tmp / "src", tmp / "boot"
            make_source(src)
            write(src, "srv/local/weather/latest/big.bin", "x" * 1000)
            write(src, "proc/should-not-copy", "x")
            write(boot, "cmdline.txt", "console=tty1 root=PARTUUID=fb556f99-02 rootfstype=ext4\n")
            write(boot, "config.txt", "arm_64bit=1\n")
            layout = tmp / "layout.json"
            layout.write_text(json.dumps({"partitiontable": {"label": "dos", "id": "0xfb556f99", "device": "/dev/mmcblk0",
                                          "unit": "sectors", "partitions": [{"start": 16384, "size": 1048576, "type": "c"},
                                                                            {"start": 1064960, "size": 61456384, "type": "83"}]}}))
            img = tmp / "out/clone.img"
            r = sh(CLONE, "--out", img, "--yes", env={"CLONE_SRC_ROOT": str(src), "CLONE_SRC_BOOT": str(boot),
                                                      "CLONE_LAYOUT": str(layout), "CLONE_NO_SERVICES": "1"})
            self.assertIn("root filesystem check ok", r.stdout)
            t = json.loads(sh("sfdisk", "-J", img).stdout)["partitiontable"]
            self.assertEqual(t["id"], "0xfb556f99")
            p1, p2 = t["partitions"]
            self.assertEqual((p1["start"], p1["size"], p1["type"]), (16384, 1048576, "c"))
            self.assertEqual(p2["start"], 1064960)
            self.assertLess(p2["size"], 61456384, "an image is minimal, not the full card")
            mnt = tmp / "mnt"
            mnt.mkdir()
            sh("mount", "-o", f"ro,loop,offset={p2['start'] * 512},sizelimit={p2['size'] * 512}", img, mnt)
            try:
                self.assertEqual((mnt / "var/lib/mesher/identity").read_bytes(), (src / "var/lib/mesher/identity").read_bytes())
                self.assertEqual((mnt / "var/lib/mesher/identity").stat().st_uid, 999)
                self.assertTrue((mnt / "etc/basestation/expand-root-pending").exists())
                self.assertTrue((mnt / "etc/systemd/system/multi-user.target.wants/basestation-expand-root.service").is_symlink())
                self.assertFalse((mnt / "srv/local/weather/latest").exists(), "weather is left out by default")
                self.assertFalse((mnt / "proc/should-not-copy").exists())
            finally:
                sh("umount", mnt)
            sh("mount", "-o", f"ro,loop,offset={p1['start'] * 512},sizelimit={p1['size'] * 512}", img, mnt)
            try:
                self.assertIn("PARTUUID=fb556f99-02", (mnt / "cmdline.txt").read_text())
            finally:
                sh("umount", mnt)
            self.assertIn("bootfs", sh("blkid", "-o", "value", "-s", "LABEL", "--probe", "--offset", str(p1["start"] * 512), img).stdout)
            sh("sh", "-c", f"cd {img.parent} && sha256sum -c {img.name}.sha256")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipUnless(os.environ.get("REAL_ARCHIVE") and os.environ.get("REAL_KEY"), "set REAL_ARCHIVE + REAL_KEY")
class RealArchiveTest(unittest.TestCase):
    """The live Pi's archive, restored into a scratch root and over a fake fresh install."""
    def test_real_archive(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        try:
            arch, key = os.environ["REAL_ARCHIVE"], os.environ["REAL_KEY"]
            r = sh(RESTORE, "-i", key, "--root", tmp / "dry", "--dry-run", arch)
            expect = os.environ.get("BASESTATION_LXMF", "")
            if expect:
                self.assertIn(expect + " (as expected)", r.stdout)
            t = tmp / "tgt"
            (t / "var/lib/mesher").mkdir(parents=True)
            new_identity(t / "var/lib/mesher/identity")
            write(t, "var/lib/mesher/mesher.db-wal", "stale")
            r = sh(RESTORE, "-i", key, "--root", t, "--yes", arch)
            print(r.stdout)
            got = sh(VENV_PY, "-c", "import sys,RNS;print(RNS.Destination.hash(RNS.Identity.from_file(sys.argv[1]),'lxmf','delivery').hex())",
                     t / "var/lib/mesher/identity").stdout.strip()
            if expect:
                self.assertEqual(got, expect)
            self.assertFalse((t / "var/lib/mesher/mesher.db-wal").exists())
            db = sqlite3.connect(t / "var/lib/mesher/mesher.db")
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            self.assertIn("messages", tables)
            print("real archive: tables", len(tables), "messages", db.execute("SELECT count(*) FROM messages").fetchone()[0])
            for rel in ("etc/mesher/mesher.env", "etc/basestation/console.json", "var/lib/mesher/config.toml",
                        "var/lib/mesher/.reticulum/config", "var/lib/mesher/.reticulum/storage/transport_identity",
                        "etc/cloudflared/config.yml", "etc/NetworkManager/system-connections/HomeWiFi_2.4.nmconnection",
                        "etc/NetworkManager/system-connections/BaseStation-Admin.nmconnection", "var/lib/basestation/beacons.csv",
                        "srv/local/manuals/clients/index.html", "var/lib/mesher/extensions/location.py",
                        "var/lib/mesher/extensions/weather.py", "var/lib/mesher/nomad.key"):
                self.assertTrue((t / rel).is_file(), rel)
            self.assertTrue(list((t / "etc/cloudflared").glob("*.json")), "tunnel credentials")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

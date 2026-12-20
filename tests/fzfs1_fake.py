"""A pretend ZFS for the encrypted shared folder tests (fzfs-1): datasets, keys and the kernel's
mount list, kept the way zfs and /proc/self/mountinfo show them."""

import os


class FakeZfs:
    """Answers the zfs commands folder_zfs runs, and writes the mount list it reads."""

    def __init__(self, mountinfo, pool, top):
        self.mountinfo, self.pool, self.top = str(mountinfo), pool, str(top)
        self.mounts = [(self.top, "zfs", pool)]
        self.ds = {}
        self.calls = []
        self.feeds = []
        self.busy = False
        self.fail_mount = False
        os.makedirs(self.top, exist_ok=True)
        self._write()

    def _write(self):
        lines = [f"{i} 1 0:{i} / {mp} rw - {fs} {src} rw" for i, (mp, fs, src) in enumerate(self.mounts, 30)]
        with open(self.mountinfo, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def path_of(self, name):
        return os.path.join(self.top, name.split("/", 1)[1])

    def mounted(self, name):
        return any(src == name for _mp, _fs, src in self.mounts)

    def __call__(self, cmd, feed=None):
        self.calls.append(list(cmd))
        self.feeds.append(feed)
        if cmd[0] == "chattr":
            return 0, "", ""
        verb, args = cmd[1], cmd[2:]
        return getattr(self, "_" + verb.replace("-", "_"))(args, feed)

    def _get(self, args, _feed):
        names, ds = args[-2].split(","), args[-1]
        d = self.ds.get(ds)
        if d is None:
            return 1, "", f"cannot open '{ds}': dataset does not exist"
        values = {
            "encryption": d["props"].get("encryption", "off"),
            "keystatus": "available" if d["loaded"] else "unavailable",
            "mounted": "yes" if self.mounted(ds) else "no",
        }
        lines = [f"{n}\t{values.get(n, d['props'].get(n, '-'))}" for n in names]
        return 0, "\n".join(lines) + "\n", ""

    def _create(self, args, feed):
        props, i = {}, 0
        while i < len(args) - 1:
            if args[i] == "-o":
                k, _, v = args[i + 1].partition("=")
                props[k] = v
                i += 2
            else:
                i += 1
        if not isinstance(feed, bytes) or len(feed) != 32:
            return 1, "", "key must be 32 raw bytes"
        self.ds[args[-1]] = {"props": props, "key": feed, "loaded": True}
        return 0, "", ""

    def _mount(self, args, _feed):
        name = args[-1]
        d = self.ds.get(name)
        if d is None or not d["loaded"] or self.fail_mount:
            return 1, "", "encryption key not loaded"
        os.makedirs(self.path_of(name), exist_ok=True)
        self.mounts.append((self.path_of(name), "zfs", name))
        self._write()
        return 0, "", ""

    def _unmount(self, args, _feed):
        name = args[-1]
        if self.busy:
            return 1, "", "cannot unmount: target is busy"
        self.mounts = [m for m in self.mounts if m[2] != name]
        self._write()
        return 0, "", ""

    def _load_key(self, args, feed):
        d = self.ds[args[-1]]
        if feed != d["key"]:
            return 1, "", "Key load error: Incorrect key provided"
        d["loaded"] = True
        return 0, "", ""

    def _unload_key(self, args, _feed):
        self.ds[args[-1]]["loaded"] = False
        return 0, "", ""

    def _set(self, args, _feed):
        k, _, v = args[0].partition("=")
        self.ds[args[-1]]["props"][k] = v
        return 0, "", ""

    def _destroy(self, args, _feed):
        self.ds.pop(args[-1], None)
        return 0, "", ""

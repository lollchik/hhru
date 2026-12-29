"""Private counter checkpoint for a guarded native homepage. Never navigates."""
from dataclasses import asdict
import json
import os
import stat
import tempfile
from uuid import uuid4

from .recommendation_evidence import Owner, observe


def checkpoint(page, *, context, profile, identity, verified_at, home, safe, root):
    """Called under the native daily/account locks, inside the home probe."""
    info = root.lstat()
    if (info.st_uid != os.getuid() or info.st_mode != stat.S_IFDIR | 0o700
            or page.context is not context or identity.get("alias") != profile
            or identity.get("owner_check") != "exact_name" or "stop" in identity
            or home.get("source") != "hh/home"):
        raise ValueError("unverified_checkpoint")
    run = uuid4().hex

    def verify(current):
        safe()
        if current.context is not context or current is not page:
            raise ValueError("context_changed")
        return Owner(profile, run, verified_at, identity.get("provenance"),
                     identity.get("name_match"), identity.get("contact_clear"),
                     "stop" in identity, identity.get("owner_http"))

    def save(total):
        if type(home.get("recommended")) is not int or total.count != home["recommended"]:
            raise ValueError("counter_changed")
        safe()
        target = root / ("recommendations-" + run + ".json")
        with tempfile.NamedTemporaryFile(dir=root) as tmp:
            tmp.write(json.dumps(asdict(total), sort_keys=True).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, target)
        fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    return observe(page, profile, verify=verify, save_total=save)

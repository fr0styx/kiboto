# Hands an update to the root service of the installed Kiboto, run with the Python of the installed version.
# In 2.1.4 update.start also takes user_id and password (an older version needs an administrator
# password); 2.1.3 and before take only image and version. Sent the new way first, then the old way
# only when the root service says update.start takes fewer arguments.
import sys

from backend import door

kw = {"image": sys.argv[1], "version": sys.argv[2] if len(sys.argv) > 2 else ""}
try:
    door.call("update.start", user_id="", password="", timeout=900, **kw)
except door.DoorError as e:
    if "update.start takes" not in str(e) or "password" in str(e):
        raise
    door.call("update.start", timeout=900, **kw)

"""Execute in the pinned Hiddify container. Stdout carries private links."""
import json
import sys
from hiddifypanel import create_app
from hiddifypanel.database import db
from hiddifypanel.models import User
from hiddifypanel.models.domain import Domain, DomainType
from hiddifypanel.panel.hiddify import get_account_panel_link


def configure(origin, relays, username):
    user = User.query.filter_by(name=username).one_or_none()
    if not user:
        raise ValueError("Create the selected user in Hiddify first")
    changed = False
    for host in [origin, *relays]:
        mode = DomainType.direct if host == origin else DomainType.relay
        row = Domain.query.filter_by(domain=host).one_or_none()
        alias = "booster-" + host.split(".")[0]
        if row:
            if row.mode != mode or row.alias != alias:
                raise ValueError("Domain already belongs to another configuration")
        else:
            db.session.add(Domain(domain=host, mode=mode, alias=alias, child_id=0,
                                  resolve_ip=False))
            changed = True
    db.session.commit()
    base = get_account_panel_link(user, origin)
    return dict(changed=changed, page=base, xray=base + "xray/", singbox=base + "singbox/")


with create_app(app_mode="cli").app_context():
    print("BOOSTER=" + json.dumps(configure(**json.loads(sys.argv[1]))))

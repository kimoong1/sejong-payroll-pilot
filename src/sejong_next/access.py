"""Local virtual accounts. A role label alone never authorizes a service call."""
from dataclasses import dataclass
from types import MappingProxyType

SCHOOL = "S01"
SCOPE_FIELDS = frozenset(("userId","user_id","user","role","actor","org","orgId","org_id",
    "school","schoolId","school_id","identity","principal","submittedBy","approvedBy"))


@dataclass(frozen=True, slots=True)
class Principal:
    userId: str
    role: str
    org: str

    @property
    def key(self):
        return f"{self.org}:{self.role}:{self.userId}"

    def public(self):
        return dict(userId=self.userId,role=self.role,org=self.org)


# The authenticated role determines the one permitted demo identity. No client
# field selects an account, a directory entry or an alternate school.
MEMBERS = (Principal("U01","editor",SCHOOL), Principal("U02","approver",SCHOOL))
GRANTS = MappingProxyType({p.role:p for p in MEMBERS})
RECORDS = MappingProxyType({p.key:p for p in MEMBERS})


def allowed(p):
    return (type(p) is Principal and type(p.userId) is str and type(p.role) is str
            and type(p.org) is str and p.org==SCHOOL and GRANTS.get(p.role)==p
            and RECORDS.get(p.key)==p)


def recorded_role(key):
    # Historical records with only a role do not imply a known person.
    if key in ("editor","approver","guest"):
        return key
    p=RECORDS.get(key)
    return p.role if p else None


def recorded_user(key):
    p=RECORDS.get(key)
    return p.userId if p else None


def event(row):
    result=dict(row)
    actor=result["actor"]
    known=RECORDS.get(actor)
    result.update(actor=recorded_role(actor),userId=recorded_user(actor),
                  org=known.org if known else None)
    return result


def independent(submitter,reviewer):
    author=RECORDS.get(submitter)
    return bool(author and author.role=="editor" and reviewer.role=="approver"
                and author.org==reviewer.org and author.userId!=reviewer.userId)

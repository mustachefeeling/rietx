- `add_body` keeps the bonds of a `Fragment` that declares them, which 1.14.0 dropped (WP-1816).
  A body built from such a fragment, with a torsion, can therefore get anti-bump rows between its own atoms where it had none, and `RESTRAINT_BODY_CONTACTS_UNCHECKED` then fires for it only about pairs that the bonds or the list leave unchecked.

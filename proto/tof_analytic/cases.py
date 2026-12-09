"""PROTOTYPE (proto/tof-analytic-20261209): build the single-bank TOF models the measurements ran on.

Real banks are read from local copies of public deposits, described by a spec JSON the caller supplies
(nothing here ships data, structures or fitted values):

  PROTO_POLARIS_SPEC  spec for case polaris1..polaris5 (POLARIS run 122381, the data deposited under CC BY 4.0
                      with doi:10.1021/acs.chemmater.2c00320; structures from that paper's SI)
  PROTO_WISH_SPEC     spec for case wish1..wish5 (WISH, Edinburgh DataShare doi:10.7488/ds/1408, CC BY 4.0)
  PROTO_POLARIS_VALUES / PROTO_WISH_VALUES   optional: a rietx FitReport JSON whose "parameters" give the
                      values the model is evaluated at (the published numbers used a converged fit's values;
                      without one the spec's start values are used, which moves timings little but not nothing)

Spec JSON: {"gss": <file or null>, "cifs": [<cif>, ...], "n_bkg": 10,
            "banks": [{"bank": n, "file": <gss, if per-bank>, "difc", "difa", "tzero", "tth", "l1", "l2",
                       "window_us": [lo, hi], <ProfileTOF keys alpha0..gam2>}, ...]}
Relative paths resolve against the spec file's folder.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import rietx as rx
from rietx.model.forward_tof import compile_tof_model
from rietx.params.vector import ParameterTable
from rietx.schemas.common import Parameter as P
from rietx.schemas.instrument import BackgroundChebyshev, ProfileTOF
from rietx.schemas.structure import Structure


def _spec(env):
    path = os.environ.get(env)
    if not path:
        raise SystemExit(f"set {env} to a spec JSON (see cases.py's docstring)")
    path = Path(path)
    return path.parent, json.loads(path.read_text())


def _values(env):
    path = os.environ.get(env)
    return json.loads(Path(path).read_text())["parameters"] if path else {}


PROFILE_KEYS = ("alpha0", "alpha1", "beta0", "beta1", "sig0", "sig1", "sig2", "gam0", "gam1", "gam2")


def build(case):
    if case.startswith("polaris"):
        h = int(case[len("polaris"):]) - 1
        root, spec = _spec("PROTO_POLARIS_SPEC")
        conv = _values("PROTO_POLARIS_VALUES")
        b = spec["banks"][h]
        cifs = [root / c for c in spec["cifs"]]
        gss, bank_no = root / spec["gss"], int(b["bank"])
        free = ["phases.*.cell.*", "phases.*.scale",
                *(f"instrument.source.profile_tof.{q}" for q in ("alpha1", "beta0", "beta1", "sig1")),
                "instrument.background.c*"]
        n_bkg = int(spec.get("n_bkg", 10))
    elif case.startswith("wish"):
        h = int(case[len("wish"):]) - 1
        root, spec = _spec("PROTO_WISH_SPEC")
        conv = _values("PROTO_WISH_VALUES")
        b = spec["banks"][h]
        cifs = [root / c for c in spec["cifs"]]
        gss, bank_no = root / b["file"], None
        free = ["phases.*.cell.*", "phases.*.scale", "instrument.source.tzero",
                *(f"instrument.source.profile_tof.{q}" for q in ("alpha1", "beta0", "beta1", "sig1")),
                "phases.0.atoms.*.biso", "phases.0.atoms.*.dof.*", "instrument.background.c*"]
        n_bkg = int(spec.get("n_bkg", 10))
    else:
        raise SystemExit(f"unknown case {case}")
    phases = []
    for cif in cifs:
        phases.extend(Structure.from_cif(str(cif)).phases)
    structure = Structure(phases=phases)

    def g(path, default=None):
        for key in (f"pattern.{h}.{path}", path):
            if key in conv:
                return float(conv[key][0])
        return default

    for ip, ph in enumerate(structure.phases):
        for k in ("a", "b", "c", "alpha", "beta", "gamma"):
            v = g(f"phases.{ip}.cell.{k}")
            if v is not None:
                getattr(ph.cell, k).value = v
        v = g(f"phases.{ip}.scale")
        if v is not None:
            ph.scale.value = v
        for j, at in enumerate(ph.atoms):
            v = g(f"phases.{ip}.atoms.{j}.biso")
            if v is not None:
                at.biso.value = v
    prof = {k: float(b.get(k, 0.0)) for k in PROFILE_KEYS}
    for k in PROFILE_KEYS:
        v = g(f"instrument.source.profile_tof.{k}")
        if v is not None:
            prof[k] = v
    profile = ProfileTOF(**{k: P(value=v, unit=None) for k, v in prof.items()})
    tz = g("instrument.source.tzero", float(b.get("tzero", 0.0)))
    ins = rx.Instrument.tof_neutron_bank(b["difc"], two_theta_bank_deg=b["tth"], difa=b.get("difa", 0.0),
                                         tzero=tz, l1_m=b["l1"], l2_m=b["l2"], profile=profile)
    ins.background = BackgroundChebyshev(coefficients=[P(value=g(f"instrument.background.c{k}", 0.0))
                                                       for k in range(n_bkg)])
    data = rx.read_pattern(gss, bank=bank_no) if bank_no is not None else rx.read_pattern(gss)
    lo, hi = b["window_us"]
    table = ParameterTable(structure, ins)
    table.set_vary(free, True)
    model = compile_tof_model(structure, ins, data, tof_limits=(float(lo), float(hi)),
                              moving_paths=set(table.moving_paths))
    return structure, ins, data, table, model, dict(bank=b.get("bank"), difc=b["difc"], tth=b["tth"],
                                                    window_us=[lo, hi], profile=prof, gss=str(gss))

"""(3+1)D superspace groups, and the structure factor of a crystal they describe.

Operators and their algebra (:mod:`.operators`), the groups derived from a
basic space group and a modulation vector, with equivalence and
standardisation (:mod:`.generation`), one-line symbols (:mod:`.symbols`), the
3D space group of a commensurate section (:meth:`SuperspaceGroup.section`),
the magnetic superspace groups — θ on the operators, {1′|000½}, and the
groups generated over a superspace group (:mod:`.magnetic`, WP-1992) — and the
nuclear structure factor of an incommensurately modulated crystal, with its
derivatives (:mod:`.structure_factor`), and the magnetic one of moments modulated
the same way (:mod:`.magnetic_structure_factor`).  The structure factors are
library functions: no schema stores a wave and no fit computes one yet (issue
#258).  The satellite
list is :mod:`rietx.crystallography.satellites`.  d = 1 only.
"""

from .generation import (
    N_BRAVAIS_CLASSES_D1,
    N_SUPERSPACE_GROUPS_D1,
    bravais_classes,
    canonical_key,
    catalogue,
    count_superspace_groups,
    equivalent,
    family_orbits,
    generate,
    standard_setting,
    standardised,
    superspace_groups,
)
from .magnetic import (
    N_MAGNETIC_SUPERSPACE_GROUPS_D1,
    N_MAGNETIC_SUPERSPACE_TYPES_D1,
    construct_type,
    count_magnetic_superspace_groups,
    family,
    magnetic_canonical_key,
    magnetic_superspace_groups,
    magnetic_symbol,
    maximal_subgroup,
    parse_magnetic_symbol,
)
from .magnetic_structure_factor import (
    ModulatedMagneticDerivatives,
    ModulatedMagneticStructureFactors,
    ModulatedMoment,
    MomentWave,
    modulated_magnetic_structure_factors,
)
from .operators import (
    IDENTITY,
    IDENTITY_PRIME,
    ModulationVector,
    Section,
    SuperspaceGroup,
    SuperspaceOperator,
    SuperspaceTransform,
    line_rule,
)
from .structure_factor import (
    Crenel,
    FourierWave,
    LegendreWave,
    ModulatedAtom,
    ModulatedDerivatives,
    ModulatedStructureFactors,
    modulated_structure_factors,
)
from .symbols import ITC_C_EXCEPTIONS, parse_symbol, symbol, symbol_candidates

__all__ = [
    "Crenel",
    "FourierWave",
    "IDENTITY",
    "IDENTITY_PRIME",
    "ITC_C_EXCEPTIONS",
    "N_MAGNETIC_SUPERSPACE_GROUPS_D1",
    "N_MAGNETIC_SUPERSPACE_TYPES_D1",
    "N_BRAVAIS_CLASSES_D1",
    "N_SUPERSPACE_GROUPS_D1",
    "LegendreWave",
    "ModulatedAtom",
    "ModulatedDerivatives",
    "ModulatedMagneticDerivatives",
    "ModulatedMagneticStructureFactors",
    "ModulatedMoment",
    "ModulatedStructureFactors",
    "ModulationVector",
    "MomentWave",
    "Section",
    "SuperspaceGroup",
    "SuperspaceOperator",
    "SuperspaceTransform",
    "bravais_classes",
    "canonical_key",
    "catalogue",
    "construct_type",
    "count_magnetic_superspace_groups",
    "count_superspace_groups",
    "equivalent",
    "family",
    "family_orbits",
    "generate",
    "line_rule",
    "magnetic_canonical_key",
    "magnetic_superspace_groups",
    "magnetic_symbol",
    "maximal_subgroup",
    "modulated_magnetic_structure_factors",
    "modulated_structure_factors",
    "parse_magnetic_symbol",
    "parse_symbol",
    "standard_setting",
    "standardised",
    "superspace_groups",
    "symbol",
    "symbol_candidates",
]

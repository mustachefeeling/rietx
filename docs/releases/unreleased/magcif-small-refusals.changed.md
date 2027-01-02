- A magCIF whose loop of superspace transforms or of `_space_group_symop_ssg_` operators holds one
  numbered but otherwise empty row (`1 ? ?`) now reads. It was refused as a modulated structure.
- A magCIF standard uncertainty that is not a number (`n/a`) or is negative is refused with the file, the
  site and the item. The first gave an error that named none of them, and the second was stored.
- `moment_ions=` or `moment_g=` naming a site that the reader dropped as a second copy of another now says
  which site to state the value under.
- A magCIF transform with a stray or doubled comma is refused with the place of the empty expression.
- `Structure.to_cif` and `Refinement.write_cif` refuse a structure whose moment states a bare element as its ion, which only a
  project saved by 1.14.0 or earlier can hold. The file it wrote could not be read back. The note on opening
  such a project also says which form factor a release before 1.14.0 used.

- A magCIF that states its transform to the BNS setting as the row of a
  `_space_group_magn_transforms` loop sourced `BNS` reads, with that row's `Pp_abc` in
  `MagneticSymmetry.setting`. Two rows sourced `BNS` are refused, naming both, and so is a `BNS`
  row that differs from `_space_group_magn.transform_BNS_Pp_abc`, which was read past without a
  word. A `BNS` row that does not read as a transform is refused beside that item too, and so is that
  item stated twice with different values. A row that holds
  only its number (`1 ? ?`) no longer refuses the file.

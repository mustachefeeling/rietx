- A magCIF block whose keys name more than one magnetic group (`_space_group_magn.id` and the
  `space_group_magn_id` of the operator, centring and `_structure` rows) or more than one structure
  (`_structure.id` and the `structure_id` of the site and moment rows) is refused, listing each name
  with the items that state it. Where the joined operators happened to form a group and no site
  label repeated, it was read as one phase holding every operator and every moment, without a word. A key with one value throughout the block reads as before.

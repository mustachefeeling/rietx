- **Two cells under one centring letter are listed as one lattice only when they centre the same face.**
  C 5.1, 7.9, 11.3 Å and C 7.9, 11.3, 5.1 Å have the same reduced cell and different lines. A cell search joined them, so a row could name two engines when each had found a different lattice. A default search now lists each such cell on its own row, with the engines that found it.
- **A prior cell is checked under every centring letter it may carry.**
  With the default letters, a centred prior was listed as P, at two to four times its primitive volume, and could not join the row of the lattice an engine had found. A cell stated in an A, B or monoclinic I setting now works as well, both in the check and as a start for `svd`.

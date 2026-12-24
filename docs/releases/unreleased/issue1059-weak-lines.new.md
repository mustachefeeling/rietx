- **The candidates that the retry without weak lines replaces are kept** (#1059). When no
  lattice has two engines behind it, `index_pattern` searches again without the lines under
  5 % of the strongest, and takes that search's list if two engines then agree. A true cell
  that differs from a smaller one by weak lines only can drop out there. The full list's
  candidates are now on `IndexingResult.replaced_candidates`, and `INDEX_WEAK_LINE_RETRY` and
  the printed result point to them.

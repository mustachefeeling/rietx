- **A magnetic width that follows a freed variable now gets the closing stage.** `closing_window_tol="auto"` turned
  the stage on only when the plan freed the width itself. A width tied to a variable refined on windows cut for its
  starting value: on a synthetic MnF₂ pattern it stopped 0.60 esd from the answer the closing stage gives, and the
  moment 0.38 esd. Such a fit takes one more solve. Set `closing_window_tol=None` for the numbers of 1.15.
  A Le Bail or Pawley fit holds these widths fixed, so it no longer runs the stage for one its plan names.

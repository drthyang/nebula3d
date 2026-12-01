- **Figure production, a tab for figures for papers.** One slice of any stage
  or of the 3D-ΔPDF, laid out after MOTIF: the figure with its rulers on the
  left, a column of controls in tabs on the right. Choose the volume, the plane
  and the position (also between two planes, interpolated), the region, the
  colormap and its saturation (chroma in OKLab, each colour's lightness kept),
  the colour range and bar, the grid (integer h, k, l, the unit cell, or the
  ticks), the frame and ticks, the font and the sizes in pt, and the canvas: a
  journal's column, or a size on paper. A section's axes are drawn at the angle
  they really make, reciprocal planes too, so a shell of constant |Q| is a
  circle in any cell; the frame is the cell's parallelogram or a rectangle.
  *Save SVG* writes the figure shown, at its size on paper, with live text and
  vector axes over one image of the slice; *Save PNG* is drawn from it at the
  dpi given, which the file records. Looks are saved by name, or to a file. The
  journal templates, rulers, PNG writer, font list and saved settings are
  MOTIF's, by the same author. It works in the server-backed app and in the
  in-browser build, and asks the server for nothing new.

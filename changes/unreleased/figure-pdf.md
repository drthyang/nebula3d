- **Figure production: Save PDF.** The figure as a PDF, for LaTeX or a
  journal: one page of the figure's size on paper, the same layout and image as
  the SVG. The frame, ticks, grid and colour bar are vector, the slice is one
  image clipped by the panel, and the lettering is text that can be searched and
  copied. It is set in the PDF's core fonts, Helvetica, Times or Courier,
  whichever is nearest the font chosen, with Symbol for the Greek they lack;
  every reader has them, so none is embedded, and they are the fonts journals
  ask for. A character none of them has is written "?", and the page says so.
  The PDF is written in the page, with no library, so it works in both run
  modes. Tests hold it to the layout: every object where the index says, the
  page's size, each line's text, font, place and anchor at Adobe's widths, the
  image's pixels and placement, and every setting that changes the SVG changes
  the PDF.

#!/usr/bin/env python3
"""Create a synthetic two-column research PDF for self-testing the extractor.
Not part of the submitted skill. Usage: make_test_pdf.py OUT.pdf"""
import sys
import pymupdf as fitz

W, H = 612, 792
LEFT, RIGHT = 50, 320
COLW = 240


def para(page, x, y, text, size=10, width=COLW):
    words = text.split()
    line = ""
    for w in words:
        trial = (line + " " + w).strip()
        if fitz.get_text_length(trial, fontname="helv", fontsize=size) > width:
            page.insert_text((x, y), line, fontsize=size, fontname="helv")
            y += size * 1.35
            line = w
        else:
            line = trial
    if line:
        page.insert_text((x, y), line, fontsize=size, fontname="helv")
        y += size * 1.35
    return y


def main(out):
    doc = fitz.open()
    left_texts = [
        ("Introduction", True),
        ("The receptor tyrosine kinase (RTK) activates RAS at the plasma membrane. "
         "This event is the first step of the signalling cascade studied here.", False),
        ("We measured the response across four doses. The wild-type response increased "
         "monotonically, while the knockout remained low.", False),
        ("Methods", True),
        ("Samples were prepared as described previously. All measurements were performed "
         "in triplicate at room temperature.", False),
    ]
    right_texts = [
        ("Results", True),
        ("Figure 1 shows the pathway. The RTK signal is transmitted to RAS and then to MAPK. "
         "Inhibition of RTK reduced the signal by 80 percent.", False),
        ("Table 1 lists the measured values. The wild type reached 9.1 arbitrary units at the "
         "highest dose, compared with 3.0 for the knockout.", False),
        ("Discussion", True),
        ("Our data support a linear cascade model. The direction of each arrow in Figure 1 "
         "follows the source text and is not inferred from correlation.", False),
    ]
    for pno in range(3):
        page = doc.new_page(width=W, height=H)
        # running header/footer
        page.insert_text((50, 28), "Synthetic Preprint · extractor self-test", fontsize=8,
                         fontname="helv", color=(0.4, 0.4, 0.4))
        page.insert_text((520, 770), f"Page {pno + 1}", fontsize=8, fontname="helv",
                         color=(0.4, 0.4, 0.4))
        if pno == 0:
            page.insert_text((50, 80), "A Synthetic Two-Column Paper for Parser Tests",
                             fontsize=17, fontname="hebo")
            page.insert_text((50, 105), "A. Author, B. Author — Example Institute",
                             fontsize=10, fontname="helv")
            page.insert_text((50, 125), "Abstract", fontsize=12, fontname="hebo")
            para(page, 50, 145,
                 "We describe a synthetic two-column document used to test reading order, "
                 "header/footer separation, section detection and table extraction. It is "
                 "not a real publication and contains no scientific claims.", width=W - 100)
            y0 = 220
        else:
            y0 = 80
        yl = y0
        for text, is_head in left_texts:
            if is_head:
                page.insert_text((LEFT, yl), text, fontsize=12, fontname="hebo")
                yl += 20
            else:
                yl = para(page, LEFT, yl, text) + 10
        yr = y0
        for text, is_head in right_texts:
            if is_head:
                page.insert_text((RIGHT, yr), text, fontsize=12, fontname="hebo")
                yr += 20
            else:
                yr = para(page, RIGHT, yr, text) + 10
        # a table-ish caption and equation on page 2
        if pno == 1:
            page.insert_text((LEFT, yl + 10), "Table 1. Measured response values.",
                             fontsize=9, fontname="hebo")
            ty = yl + 30
            for i, row in enumerate([["dose (uM)", "WT", "KO"],
                                     ["0.1", "1.2", "0.8"],
                                     ["1", "3.4", "1.1"],
                                     ["10", "7.8", "2.2"],
                                     ["100", "9.1", "3.0"]]):
                for j, cell in enumerate(row):
                    page.insert_text((LEFT + j * 70, ty + i * 14), cell, fontsize=8,
                                     fontname="helv")
            page.insert_text((RIGHT, yr + 10), "E = m c^2    (1)", fontsize=11,
                             fontname="helv")
    doc.save(out)
    doc.close()
    print(out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "test.pdf")

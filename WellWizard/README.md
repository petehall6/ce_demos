# 🧙‍♂️ Well Wizard

Well Wizard is a small Streamlit app that turns genome-editing NGS results into reports outside collaborators can read directly.

When a core facility sequences samples for a collaborator, the results are labeled by the **core's** plate and well IDs (for example, `Lab-Plate01-A01`). The collaborator knows the same samples by **their own** names, such as `KO clone 3` or `Parental`. Matching the two by hand across hundreds of wells is slow and error-prone. Well Wizard combines the core's plate records, the collaborator's plate map, and the service request, then produces a copy of the results with every row labeled by the collaborator's sample name.

It works on the per-amplicon CSV files produced by the [DeepFry pipeline](<!-- TODO: link to DeepFry repo -->).

> **About this repository**
> This is a code showcase. The results directory and lab-specific naming conventions have been replaced with placeholders, and no real sample data is included.

<!-- TODO: add a screenshot or short GIF of the app, e.g. docs/well_wizard.png -->

---

## Workflow

```mermaid
flowchart LR
    A[Index Details<br/>core plate records] --> D[Naming table]
    B[End User Plate Map<br/>collaborator sample names] --> D
    C[SRM Export<br/>service request] --> D
    D --> E[Pick amplicon folder<br/>& result file]
    E --> F[Collaborator-labeled<br/>Excel report]
```

1. **Select the NGS run date.** The app uses this date to find the run's results folder.
2. **Upload three Excel files** in the sidebar:

   | File | Provides | Columns used |
   |---|---|---|
   | Index Details (`.xlsx`) | The core's plate records for the run (header on row 2) | `Plate`, `Sample` (the plate name) |
   | End User Plate Map (`.xlsx`) | The collaborator's sample names by well | `Well`, `Sample` |
   | SRM Export (`.xls`) | The service request the samples belong to | `Principal Investigator`, `Requested By`, `Project #`, `Gene Name/Gene ID`, `SRM Order #` |

3. **Review and select.** Each upload is shown as an editable table. Check the plate in the Index Details table, keep or uncheck samples in the plate map (all are selected by default), and select exactly one service request.
4. **Create Naming Table.** The app merges the selections into one table. It carries the plate and order number down to every sample and attaches the project number. It also searches the run folder for amplicon result folders matching that project number.
5. **Fill in the gaps.** Enter the core well number for each sample and choose the amplicon folder from a dropdown. Before continuing, the app flags any rows with empty cells.
6. **Find Result Files.** The app lists the result CSVs in the chosen amplicon folder.
7. **Name Selected Result Files.** Pick one CSV. The app writes a new Excel report next to it and shows a preview in the browser.

---

## How the matching works

DeepFry names each sample `<Plate>-<Well>`, for example `Lab-Plate01-A01`. Well Wizard rebuilds that same key for every row of the collaborator's plate map:

- Plate numbers from the index file are normalized to a fixed, zero-padded format.
- Well IDs are zero-padded (`A1` → `A01`) so they match DeepFry's naming.

The results are then **left-joined onto the collaborator's sample list**. The report therefore contains exactly the collaborator's samples, in their order and with their names. Samples with no sequencing result show `NA` instead of being dropped, so it's obvious which wells failed.

The output is saved as:

```
<original_result_name>_SRM<order_number>_<requester_initials>.xlsx
```

The requester's initials are taken from the `Requested By` field (`Last, First` → `FL`). The original DeepFry CSV is never modified. The app works on a temporary copy and removes it when it's done.

---

## Running it

```bash
pip install streamlit pandas openpyxl xlrd
streamlit run well_wizard.py
```

Before running it, set `NGS_MAIN_DIR` at the top of `well_wizard.py` to the root folder of your NGS results. The app expects this layout:

```
<NGS_MAIN_DIR>/
└── <MMDDYY>/                 # one folder per sequencing run
    └── joined/
        └── <amplicon_id>/    # one folder per amplicon (DeepFry output)
            └── <amplicon_id>_<date>.csv
```

---

## Current scope

- The app processes one plate, one service request, and one result file per pass. Multi-plate orders are handled by repeating the steps.
- The input columns listed above follow the lab's export formats. Other sources would need their column names mapped.

---

## Tech stack

- **Python:** Streamlit, pandas, openpyxl, xlrd
- **UI patterns:** Streamlit session state across reruns, editable `st.data_editor` tables with checkbox and dropdown columns, and input validation before file operations

---

## Author

[Your Name] · [LinkedIn / email]

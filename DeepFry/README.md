## Author

Pete Hall, Lead Researcher
Center for Advanced Genome Engineering
St. Jude Children's Research Hospital

# DeepFry: CRISPR Amplicon NGS Analysis Pipeline

DeepFry is a production pipeline for analyzing targeted amplicon sequencing (NGS) from CRISPR genome-editing experiments. Given raw paired-end reads from a sequencing run and a set of amplicon definitions, it identifies the editing outcomes in every sample. For each sample it reports the indel sizes, how often they occur, whether they preserve the reading frame, which designed sequences are present, and an estimated zygosity call for each clone.

The pipeline runs on the SJCRH HPC cluster using the LSF scheduler. It processes a full sequencing run, often hundreds of samples across dozens of amplicons, from raw `fastq.gz` files to per-amplicon CSV, Excel, and FASTA reports without manual intervention.

> **About this repository**
> This is a showcase of the pipeline's core components, prepared for code review. It is not runnable as-is. Supporting scripts are intentionally omitted (see [Omitted components](#omitted-components)), and environment-specific paths, cluster settings, and contact lists have been replaced with placeholders.

---

## Pipeline overview

| 1. Setup | Validates arguments and creates the scratch, log, and output directories, with group-shared permissions and default ACLs. | `ngs_deepfry.sh` |
| 2. Transfer | Streams `fastq.gz` files from the sequencing core over a `tar` pipe on a high-I/O queue. | `ngs_deepfry.sh` |
| 3. Decompress | Unzips files in parallel with `pigz`: 4 files at a time, 2 threads each. | `ngs_deepfry.sh` |
| 4. Join reads | Merges paired-end reads into single amplicon reads with PEAR, one LSF job per sample. | *omitted helper* |
| 5. Prepare definitions | Normalizes file names and converts each amplicon definition script into a JSON manifest. | `prep_python_for_deepfry.py` |
| 6. Analyze | Scans every joined FASTQ **once**, matching reads against all amplicons at the same time. | `deep_fry.py` |
| 7. Report | Computes indel statistics and zygosity, then writes the CSV, Excel, FASTA, and summary files. | `clone_check_main_multi.py` |
| 8. Deliver | Renames outputs with the run date, copies results to shared storage, and emails status updates. | `ngs_deepfry.sh` |

Stages are chained as LSF jobs with explicit dependencies (`bsub -w 'ended(...)'`), so the whole run is submitted with a single command and each step starts automatically when the one before it finishes:

```bash
bash ngs_deepfry.sh <sequencing_run_dir> <run_date>
```

---

## Core components

### `ngs_deepfry.sh`: orchestration

The entry point. It turns a sequencing run directory and a run date into a complete, dependency-ordered chain of cluster jobs.

- Sets up a group-shared scratch workspace (`setgid` plus default ACLs), so everyone on the team can read and clean up files created by any user.
- Uses scheduler queues matched to each job's workload: `heavy_io` for bulk transfer, multi-core `standard` jobs for decompression, and `archiving` for copies to long-term storage.
- Moves data with `tar` pipes instead of file-by-file `cp`, which transfers large sets of files much faster.
- Uses a mix of blocking (`-K`) and dependency-based (`-w`) submissions, so the script waits only where a later step needs the result on disk.
- Sends email notifications at key milestones: run started, analysis started and finished, and results delivered.

### `prep_python_for_deepfry.py`: definition parsing

Each amplicon is described by a small Python script (a *crispy*). The script names the full reference amplicon, two anchor sequences that flank the edit site, and a list of labeled test sequences, such as the wild type and each designed edit. These scripts are written by hand by bench scientists, so this step makes them safe and consistent for automated analysis.

- **Parses the scripts with Python's `ast` module instead of running them.** Only literal assignments inside `main()` are evaluated, plus the `str(...)`/`str.upper(...)` patterns that appear in real files. Untrusted, hand-edited code never runs, and anything unexpected is rejected with a clear error.
- Normalizes file names (removes spaces) and resolves name collisions deterministically.
- Writes one JSON manifest per amplicon, plus a skip log explaining why any script was excluded, so failures are easy to see instead of passing silently.

This replaced an older approach that rewrote each script in place with `sed` and ran it as its own job.

### `deep_fry.py`: single-pass multi-amplicon analysis

The performance-critical core. Earlier versions ran a separate analysis job for each amplicon, and each job re-read every FASTQ in the run, so run time grew with *amplicons × files*. DeepFry reads each FASTQ **once** and matches every read against every amplicon at the same time.

- Builds three [Aho-Corasick] automatons (start anchors, end anchors, and wild-type sequences) with `pyahocorasick`. Each read is then searched for all anchors of all amplicons in time roughly linear in the read length, no matter how many amplicons are defined.
- Handles amplicons that share an anchor sequence by mapping each match to *all* the amplicon IDs that use it.
- Processes FASTQ files in parallel with a thread pool and large buffered reads.
- Keeps results for each amplicon in typed `dataclass` accumulators, then merges them per amplicon after all files are processed.
- Writes the same output files, in the same folder layout, as the per-amplicon version it replaced, so downstream users and tools didn't have to change.
- Falls back to parsing the definition scripts directly if no JSON manifests are present.

### Time savings: DeepFry cuts analysis time in approximately half
- Each NGS batch was analyzed three times using the current and DeepFry pipeline and averaged 

NGS Run| Pipeline | Total Time (hrs/mins) | Time Saved |
033126 | Current  |           1:20        |            |
       | DeepFry  |           0:37        | 43 mins    |
041626 | Current  |           0:29        |            |
       | DeepFry  |           0:15        | 14 mins    |
042126 | Current  |           0:52        |            |
       | DeepFry  |           0:28        | 24 mins    |


**Impact:** a run of N samples × M amplicons dropped from X hours to Y minutes. -->

### `clone_check_main_multi.py`: statistics and reporting

A shared library of analysis and output functions (it can also run as a standalone single-amplicon checker).

- **Indel calling.** For each read containing both anchors, the indel size is the distance between the anchors minus the reference distance. Negative values are deletions and positive values are insertions.
- **Frame classification.** Reads are split into unedited (0 bp), in-frame (a multiple of 3), and out-of-frame indels, reported as percentages.
- **Test-sequence detection.** Counts reads containing each labeled sequence, such as the wild type or a designed edit, within the region between the anchors.
- **Zygosity estimation.** A vectorized rule-based classifier looks at how reads are distributed across each sample's top indels, checking dominance, allele balance ratios, and background noise, to call the likely zygosity of each clone. It then adds a frequency table of the calls.
- **Excel output** with `openpyxl`: conditional formatting highlights in-frame indels above 2% of reads, so reviewers can spot potentially functional edits at a glance.

---

## Outputs

For each amplicon, the pipeline writes a folder containing:

| File | Contents |
|---|---|
| `<amplicon>_<date>.csv` | One row per sample: total reads, test-sequence counts and percentages, the top 8 indels with read shares, 0 bp / in-frame / out-of-frame percentages, and QC metrics |
| `<amplicon>_<date>_in_frame.xlsx` | The same table sorted by zygosity, with in-frame indels highlighted and a zygosity frequency table |
| `results_counter <amplicon>_<date>.fa` | The most common sequences for each sample in FASTA format, for alignment and visual inspection |
| `results_counter <amplicon>_<date>.txt` | A readable summary of each sample's indel distribution and top sequences |

Samples below a minimum read threshold (20 reads by default) are excluded. If an amplicon has no qualifying samples, the pipeline writes a clearly named `NO HITS FOUND` file.

---

## Omitted components

The following parts of the production pipeline are not included in this repository. Some are thin wrappers or tied to the local environment, and some are unrelated to the code being reviewed:

- **Read-joining wrapper.** Submits one PEAR job per sample to merge paired-end reads.
- **Scheduler wrapper for the prep step.** A short `bsub` wrapper around `prep_python_for_deepfry.py`.
- **Visualization scripts.** Plot per-amplicon indel distributions and summary bar charts after a run.
- **Notification templates.** Email text sent to the lab when a run starts and finishes.
- **Amplicon definition scripts and sequencing data.** These contain experimental data and are not public.
- **Legacy scripts** from earlier versions of the pipeline, replaced by the components above.

---

## Tech stack

- **Languages:** Bash, Python 3
- **Python libraries:** pandas, NumPy, pyahocorasick, openpyxl
- **HPC / tools:** IBM Spectrum LSF, PEAR, pigz, GNU tar, POSIX ACLs
- **Techniques:** multi-pattern string matching (Aho-Corasick), AST-based safe parsing, parallel I/O, scheduler dependency chaining

---



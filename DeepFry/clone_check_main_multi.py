#!/usr/bin/env python3
"""
Optimized CRISPR Clone Checker

Performance improvements over original:
1. Multiprocessing for parallel FASTQ file processing
2. Cached string lookups (find() called once, not multiple times)
3. Vectorized pandas operations instead of row-by-row iteration
4. defaultdict to avoid initialization loops
5. Pre-computed values moved outside loops
6. Efficient file reading with larger buffer
7. Reduced redundant dictionary lookups using .items()
"""

import os
import glob
import re
import math
import pandas as pd
import numpy as np
import time

from collections import Counter, OrderedDict, defaultdict
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import cpu_count 
from functools import partial
from openpyxl import Workbook
from openpyxl.utils.dataframe import dataframe_to_rows
from openpyxl.utils import get_column_letter
from openpyxl.styles import PatternFill
from openpyxl.formatting.rule import FormulaRule
from datetime import datetime



start_time = time.time()

TOP_COMMON = 8
MIN_READS = 20
WORKERS = 8
RECORD_BUFFER = TOP_COMMON + 4 #additional hits for results_counter and fa files


# =============================================================================
# Configuration
# =============================================================================

def get_parameters():
    """Return default parameters for clone checking.

    The values below are a synthetic example (randomly generated sequence,
    not a real locus). Replace them with a real amplicon definition and the
    location of your joined FASTQ files.
    """
    ID = "EXAMPLE_AMPLICON"
    the_Seq = str.upper(
        "AGACTTTCAAAGATATGCTGGGTAGAGGTCGAGGTTATTATTTGTTACCAATTCTCATTGTGTTTCGGAACTTGCGTTTTAGGTATGTCTTAGTGACTCTAAATACCAAGGCAGTCCTCGATCCGTTCCTAATAAGGAATGGTGATTCCCTGTCATACCA"
    )
    the_Seq_start = str.upper("GAGGTTATTATTT")
    the_Seq_end = str.upper("ATCCGTTCCTAAT")
    fastq_files = '/path/to/run/fastq/joined/*.fastq'
    test_list = [
        "g1",
        str.upper("TGTTTCGGAACTTGCGTTTTAGG"),
        "g2",
        str.upper("TGCGTTTTAGGTATGTCTTAGTG"),
    ]
    return ID, the_Seq, the_Seq_start, the_Seq_end, fastq_files, test_list


# =============================================================================
# Utility Functions
# =============================================================================

def pairwise(iterable):
    """s -> (s0, s1), (s2, s3), (s4, s5), ..."""
    a = iter(iterable)
    return zip(a, a)


def make_project_directory(save_dir):
    """Create project directory if it doesn't exist."""
    os.makedirs(save_dir, exist_ok=True)


def get_col_widths(dataframe):
    """Calculate optimal column widths for Excel export."""
    return [
        max(len(str(s)) for s in dataframe[col].values.tolist() + [col]) + 2
        for col in dataframe.columns
    ]


# =============================================================================
# Core CRISPY Functions
# =============================================================================

def process_single_fastq(fastq_path, the_Seq_start, the_Seq_end, normal_distance, 
                         test_dict, raw_wt_seq, first_item_key):
    """
    Process a FASTQ file and return results.

    Args:
        fastq_path: Path to the FASTQ file
        the_Seq_start: Start anchor sequence
        the_Seq_end: End anchor sequence  
        normal_distance: Expected WT distance between anchors
        test_dict: OrderedDict of {name: sequence} to search for
        raw_wt_seq: The first sequence in test_dict for WT counting
        first_item_key: The key of the first item in test_dict
        min_reads: Minimum reads required to report results
        
    Returns:
        dict with results or None if below threshold
    """
    # Initialize counters using defaultdict
    dict_Counters = defaultdict(int)
    c_Counter = 0
    start_counter = 0
    end_counter = 0
    raw_wt_counter = 0
    
    indel_size_list = []
    line_list = []
    
    end_offset = 9
    
    # Process file with buffered reading
    try:
        with open(fastq_path, 'r', buffering=5120*1024) as f:  # 5MB buffer
            for line in f:
                # Check for raw WT sequence (for SNP detection)
                if raw_wt_seq in line:
                    raw_wt_counter += 1
                
                # Cache find() results - major optimization
                starty = line.find(the_Seq_start)
                endy = line.find(the_Seq_end)
                
                if starty > 0 and endy > 0:
                    c_Counter += 1
                    start_counter += 1
                    end_counter += 1
                    
                    # Calculate indel size
                    distance = endy - starty - normal_distance
                    indel_size_list.append(distance)
                    
                    # Extract relevant segment once
                    segment = line[starty:endy + end_offset]
                    line_list.append(segment)
                    
                    # Check for test sequences - use .items() to avoid repeated lookups
                    for item, sequence in test_dict.items():
                        if sequence in segment:
                            dict_Counters[item] += 1
                            
                elif starty > 0:
                    start_counter += 1
                elif endy > 0:
                    end_counter += 1
                    
    except IOError as e:
        print(f"Error reading {fastq_path}: {e}")
        return None
    
    # Skip if below minimum read threshold
    if c_Counter <= MIN_READS:
        return None
    
    # Calculate SNP test ratio
    try:
        SNP_test = f"{start_counter / end_counter:.2f}"
    except ZeroDivisionError:
        SNP_test = "NA"
    
    # Calculate raw WT counter ratio
    try:
        raw_wt_ratio = f"{raw_wt_counter} ({raw_wt_counter / dict_Counters[first_item_key]:.1f})"
    except (ZeroDivisionError, KeyError):
        raw_wt_ratio = str(raw_wt_counter)
    
    # Extract well name from path
    filename = os.path.basename(fastq_path)
    i_write = "-".join(filename.split("-")[0:3])
    
    # Build result dictionary
    result = {
        'path': fastq_path,
        'name': i_write,
        'c_Counter': c_Counter,
        'dict_Counters': dict(dict_Counters),
        'indel_size_list': indel_size_list,
        'line_list': line_list,
        'SNP_test': SNP_test,
        'raw_wt_counter': raw_wt_ratio,
    }
    
    print(f"Found hit: {result['name']} with reads={c_Counter} in {fastq_path}")
    return result


def quantify_indel_types(indel_size_list, c_Counter):
    """
    Quantify percentages of 0bp, in-frame, and out-of-frame indels.
    
    Returns dict with '0bp', 'In-frame', 'Out-of-frame' percentages.
    """
    if c_Counter == 0:
        return {'0bp': '0.00', 'In-frame': '0.00', 'Out-of-frame': '0.00'}
    
    counter_dict = Counter(indel_size_list)
    
    zero_bp = 0.0
    inframe = 0.0
    outframe = 0.0
    
    for indel_size, count in counter_dict.items():
        percentage = (count / c_Counter) * 100
        if indel_size == 0:
            zero_bp = percentage
        elif abs(indel_size) % 3 == 0:
            inframe += percentage
        else:
            outframe += percentage
    
    return {
        '0bp': f"{zero_bp:.2f}",
        'In-frame': f"{inframe:.2f}",
        'Out-of-frame': f"{outframe:.2f}"
    }


def make_counter_record(result, test_dict):
    """
    Create a summary record from processing results.
    
    Args:
        result: Dict from process_single_fastq
        test_dict: OrderedDict of test sequences
        
    Returns:
        OrderedDict suitable for DataFrame creation
    """
    indel_size_list = result['indel_size_list']
    c_Counter = result['c_Counter']
    dict_Counters = result['dict_Counters']
    
    temp_dict = OrderedDict()
    temp_dict["Name"] = result['name']
    temp_dict["Sample"] = ""
    
    # Add test sequence counts and percentages
    for key in test_dict.keys():
        count = dict_Counters.get(key, 0)
        if c_Counter > 0:
            pct = (count / c_Counter) * 100
            temp_dict[key] = f"{count} ({pct:.1f}%)"
            temp_dict[f"%{key}"] = f"{pct:.1f}"
        else:
            temp_dict[key] = "0 (0.0%)"
            temp_dict[f"%{key}"] = "0.0"
    
    temp_dict["Total"] = c_Counter
    temp_dict["SNP_test"] = result['SNP_test']
    temp_dict["raw_wt_counter"] = result['raw_wt_counter']
    
    # Total indel percentage
    if c_Counter > 0:
        non_zero = sum(1 for x in indel_size_list if x != 0)
        temp_dict["Total_indel"] = f"{(non_zero / c_Counter) * 100:.1f}%"
    else:
        temp_dict["Total_indel"] = "0.0%"
    
    # Indel type quantification
    indel_types = quantify_indel_types(indel_size_list, c_Counter)
    temp_dict.update(indel_types)
    
    # Top indels
    top_indels = Counter(indel_size_list).most_common(RECORD_BUFFER)
    
    # Pad with NA if fewer than RECORD_BUFFER
    while len(top_indels) < RECORD_BUFFER:
        top_indels.append(("NA", "NA"))
    
    for i, (indel, count) in enumerate(top_indels, 1):
        temp_dict[f"#{i}-Indel"] = indel
        if isinstance(count, int) and c_Counter > 0:
            pct = (count / c_Counter) * 100
            temp_dict[f"#{i}-Reads(%)"] = f"{count} ({pct:.1f}%)"
        else:
            temp_dict[f"#{i}-Reads(%)"] = "NA"
    
    return temp_dict


def generate_fa_records(result):
    """Generate FASTA format records for top sequences."""
    fa_records = []
    i_write = result['name']
    indv_rec = []
    
    top_seqs = Counter(result['line_list']).most_common(RECORD_BUFFER)
    
    for idx, (seq, count) in enumerate(top_seqs, 1):
        #appending each record as a list and then sorting the whole list at once
        if count > MIN_READS:
            seq = seq + "\n"
            indv_rec = f">{i_write}_#{idx}_(reads={count})" + "\n" + seq + "\n"
            
            fa_records.append(indv_rec)

    
    return fa_records


# =============================================================================
# Zygosity
# =============================================================================

def zygosity_vectorized(df):
    """
    Vectorized zygosity analysis - much faster than row-by-row iteration.
    """
    df = df.copy()
    
    # Extract percentage values using vectorized string operations
    def extract_pct(col_name):
        """Extract percentage from 'count (X.X%)' format."""
        if col_name not in df.columns:
            return pd.Series([0.0] * len(df), index=df.index)
        
        def parse_pct(val):
            if pd.isna(val) or val == "NA":
                return 0.0
            try:
                match = re.search(r'\((\d+\.?\d*)%\)', str(val))
                return float(match.group(1)) if match else 0.0
            except:
                return 0.0
        
        return df[col_name].apply(parse_pct)
    
    # Extract percentages for reads 1-8
    rd = {}
    for i in range(1, TOP_COMMON + 1):
        col = f"#{i}-Reads(%)"
        rd[i] = extract_pct(col)
    
    # Vectorized sort column calculations
    def calc_sort(indel_col):
        """Calculate sort value from indel column."""
        if indel_col not in df.columns:
            return pd.Series([-1] * len(df), index=df.index)
        
        def compute(val):
            if pd.isna(val) or val == "NA" or isinstance(val, str):
                return -1
            try:
                return -round(math.sqrt(abs(int(val) % 3)))
            except:
                return -1
        
        return df[indel_col].apply(compute)
    
    # Calculate sort columns
    df['sort_1'] = calc_sort('#1-Indel')
    
    for i in range(2, 6):
        threshold = 17 if i <= 2 else 12
        indel_col = f'#{i}-Indel'
        
        mask = rd[i] > 2  # Only count if > 2%
        sort_vals = calc_sort(indel_col)
        df[f'sort_{i}'] = np.where(mask, sort_vals, -1)
    
    # Calculate zygosity
    def calc_zygosity(row):
        """Determine zygosity based on read distribution."""
        rd_vals = [rd[i].loc[row.name] for i in range(1, TOP_COMMON + 1)]
        
        # Count significant reads
        rd_type = 0
        for i, val in enumerate(rd_vals):
            threshold = 17 if i < 2 else 8
            background_threshold = 5
            
            if val >= threshold:
                rd_type += 1
            elif i >= 2 and val >= background_threshold:
                return None  # High background
        
        # Determine zygosity
        if rd_vals[0] >= 95:
            return 1
        elif rd_type == 2:
            ratio = rd_vals[0] / rd_vals[1] if rd_vals[1] > 0 else 0
            if ratio >= 2.6:
                return 4
            elif ratio >= 1.5:
                return 3
            else:
                return 2
        elif rd_type == 3:
            ratio = rd_vals[0] / rd_vals[1] if rd_vals[1] > 0 else 0
            return 4 if ratio >= 1.4 else 3
        elif rd_type == 4:
            return 4
        elif rd_type == 5:
            return 5
        else:
            return None
    
    # Apply zygosity calculation
    zygosity_series = df.apply(calc_zygosity, axis=1)

    # Attach before sorting/reset to preserve index alignment
    df['Zygosity'] = zygosity_series

    # Sort and clean up
    sort_cols = ['sort_1', 'sort_2', 'sort_3', 'sort_4', 'sort_5']
    df = df.sort_values(
        by=sort_cols + ['Total'],
        ascending=[True, True, True, True, True, False]
    )

    # Drop sort columns and reset index
    df = df.drop(columns=sort_cols, errors='ignore')
    df = df.reset_index()

    # Move Zygosity to column position 1
    z_col = df.pop('Zygosity')
    df.insert(1, 'Zygosity', z_col)
    
    # Add zygosity frequency table
    zyg_counts = df['Zygosity'].value_counts().reset_index()
    zyg_counts.columns = ['Zygosity', 'Sample']
    
    label_row = pd.DataFrame({
        'Name': ['Zyg Frequency Table'],
        'Zygosity': ['Zygosity'],
        'Sample': ['Frequency']
    })
    
    zyg_table = pd.concat([label_row, zyg_counts], ignore_index=True)
    df = pd.concat([df, zyg_table], ignore_index=True)
    
    df = df.set_index('Name')
    return df


# =============================================================================
# Excel Output
# =============================================================================

def create_in_frame_excel(df, f_name, fill_color="FFC7CE"):
    """
    Create Excel file with in-frame indels highlighted.
    """
    f_name = f"{f_name}_{datetime.today().strftime('%m_%d_%Y')}_in_frame.xlsx"
    
    wb = Workbook()
    ws = wb.active
    
    df = df.reset_index()
    rows = df.shape[0] + 1
    
    for r in dataframe_to_rows(df, index=False, header=True):
        ws.append(r)
    
    fill = PatternFill(bgColor=fill_color)
    
    # Find indel columns
    pat = re.compile(r"#\d-[A-z]")
    indel_cols = []
    
    for c, cell in enumerate(ws[1], 1):
        if cell.value and pat.match(str(cell.value)):
            indel_cols.append((c, cell.value))
    
    if len(indel_cols) >= 2:
        start_col = get_column_letter(indel_cols[0][0])
        end_col = get_column_letter(indel_cols[-1][0])
        
        # Get the reads column for percentage checking
        reads_col = get_column_letter(indel_cols[1][0])
        
        start_cell = f"{start_col}2"
        reads_cell = f"{reads_col}2"
        end_cell = f"{end_col}{rows}"
        
        try:
            ws.conditional_formatting.add(
                f"{start_cell}:{end_cell}",
                FormulaRule(
                    formula=[
                        f'IF(AND(MOD({start_cell},3)=0,VALUE(MID({reads_cell},SEARCH("(",{reads_cell},1)+1,SEARCH(")",{reads_cell},1)-1-SEARCH("(",{reads_cell},1)))>2%),"True","False")'
                    ],
                    fill=fill,
                ),
            )
        except Exception as e:
            print(f"Conditional formatting error: {e}")
    
    # Set column widths
    for i, width in enumerate(get_col_widths(df), 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    
    wb.save(f_name)
    print(f"Excel file saved: {f_name}")

# =============================================================================
# Hit Counter and Summary
# =============================================================================

def search_fastq(ID, the_Seq, the_Seq_start, the_Seq_end, fastq_files, test_list):
    """
    Main function to search FASTQ files for CRISPR clones.
    
    Uses multiprocessing for parallel file processing.
    """
    # Setup
    test_dict = OrderedDict(pairwise(test_list))
    
    if not test_dict:
        test_dict = {"placeholder": "GAATTC"}
    
    # Get first item for WT counting
    first_item_key = next(iter(test_dict))
    raw_wt_seq = test_dict[first_item_key]
    
    # Calculate expected WT distance
    normal_distance = the_Seq.find(the_Seq_end) - the_Seq.find(the_Seq_start)
    
    # Create output directory
    save_dir = os.path.join(os.getcwd(), ID) + "/"
    make_project_directory(save_dir)
    
    print(f"Output directory: {save_dir}")
    print(f"Expected WT distance: {normal_distance}")
    
    if normal_distance < 0:
        print("WARNING: Expected WT distance is negative! Check seq_start and seq_end.")
    
    # Get list of FASTQ files
    fastq_list = glob.glob(fastq_files)
    print(f"Found {len(fastq_list)} FASTQ files to process")
    
    if not fastq_list:
        print("No FASTQ files found!")
        return
    
    print(f"Processing with {WORKERS} workers...")
    
    # Create partial function with fixed parameters
    process_func = partial(
        process_single_fastq,
        the_Seq_start=the_Seq_start,
        the_Seq_end=the_Seq_end,
        normal_distance=normal_distance,
        test_dict=test_dict,
        raw_wt_seq=raw_wt_seq,
        first_item_key=first_item_key,
    )
    

    with ProcessPoolExecutor(max_workers=WORKERS) as executor:
        results = list(executor.map(process_func, fastq_list))
        
    
    # Filter out None results (below threshold)
    results = [r for r in results if r is not None]
    
    print(f"Found {len(results)} hits. Threshold ({MIN_READS} reads)")
    
    if not results:
        print("No samples met the minimum read threshold.")
        
        txt_path = f"{save_dir} NO HITS FOUND - {ID}.txt"
        with open(txt_path, 'w') as f:
            f.write(f"{ID}\n")
            f.write(f"the_Seq_start: {the_Seq_start}\n")
            f.write(f"the_Seq_end: {the_Seq_end}\n")
            f.write("Test_Sequences:\n")
            for key, value in test_dict.items():
                f.write(f"{key}: {value}\n")
            f.write(f"\nTotal wells with product: {len(results)}\n\n")
        return
    
    
    print("Generating summary outputs...")
    
    # Generate summary records
    summary_records = []
    all_fa_records = []
    master_record = []
    file_names = []
    
    for result in results:
        # Create counter record for DataFrame
        record = make_counter_record(result, test_dict)
        summary_records.append(record)
        
        # Generate FA records
        fa_recs = generate_fa_records(result)
        if fa_recs:
            all_fa_records.extend(fa_recs)
             
        # Text record for results file
        indel_summary = Counter(result['indel_size_list']).most_common(RECORD_BUFFER)
        entry_header = (
            f"{result['name']} TOTAL:{result['c_Counter']} "
            f"{result['dict_Counters']} "
            f"{indel_summary}"
         )
        entry_sequences = "\n".join(f"{seq} {count}" for seq, count in Counter(result['line_list']).most_common(RECORD_BUFFER))
        text_record = f"{entry_header}\n{entry_sequences}"
        master_record.append(text_record)
        file_names.append(result['path'])
    # Build DataFrame
    pd_columns = ["Name", "Sample", "Total", "Total_indel"]
    
    # Add test sequence columns
    for key in reversed(list(test_dict)):
        pd_columns.insert(3, key)
    
    # Add indel columns
    for i in range(1, TOP_COMMON + 1):
        pd_columns.extend([f"#{i}-Indel", f"#{i}-Reads(%)"])
    
    pd_columns.extend(["SNP_test", "raw_wt_counter", "0bp", "In-frame", "Out-of-frame"])
    
    # Add percentage columns
    for key in test_dict.keys():
        pd_columns.append(f"%{key}")
    
    df = pd.DataFrame.from_records(summary_records,columns=pd_columns)
    df = df.set_index("Name")
    
    # Calculate test sequence sum
    pct_cols = [col for col in df.columns if col.startswith('%')]
    for col in pct_cols:
        df[col] = pd.to_numeric(df[col], errors='coerce')
    
    if pct_cols:
        df['Test_Seq_Sum'] = np.round(df[pct_cols].sum(axis=1), 2)
    
    df['File Name'] = file_names
    df = df.sort_index()
    df = df[pd.notnull(df["Total"])]
        
    # Save CSV
    csv_path = f"{save_dir}{ID}_{datetime.today().strftime('%m_%d_%Y')}.csv"
    df.to_csv(csv_path)
    print(f"CSV saved: {csv_path}")
    
    # Zygosity analysis and Excel output
    try:
        z_df = zygosity_vectorized(df)
        create_in_frame_excel(z_df, save_dir + ID)
    except Exception as e:
        print(f"Zygosity/Excel error: {e}")
    
    # Write text results file
    date_str = datetime.today().strftime('%m_%d_%Y')
    txt_path = f"{save_dir}results_counter {ID}_{date_str}.txt"
    
    with open(txt_path, 'w') as f:
        f.write(f"{ID}\n")
        f.write(f"the_Seq_start: {the_Seq_start}\n")
        f.write(f"the_Seq_end: {the_Seq_end}\n")
        f.write("Test_Sequences:\n")
        for key, value in test_dict.items():
            f.write(f"{key}: {value}\n")
        f.write(f"\nTotal wells with product: {len(results)}\n\n")
        for record in sorted(master_record):
            f.write(record + "\n\n")
    
    # Write FA file
    fa_path = f"{save_dir}results_counter {ID}_{date_str}.fa"
    with open(fa_path, 'w') as f:
        for line in sorted(all_fa_records):
            f.write(line)
    
    print(f"Total wells with product: {len(results)}")
    print("Done!")
    
    end_time = time.time()
    print(f"{'='*80}")
    print(f"Total processing time: {end_time - start_time:.2f} seconds)")
    print(f"{'='*80}")
          



def main():
    """Main entry point."""
    print("Running optimized clone checker...")
    print(f"Available CPU cores: {cpu_count()}")
    
    ID, the_Seq, the_Seq_start, the_Seq_end, fastq_files, test_list = get_parameters()
    
    search_fastq(
        ID=ID,
        the_Seq=the_Seq,
        the_Seq_start=the_Seq_start,
        the_Seq_end=the_Seq_end,
        fastq_files=fastq_files,
        test_list=test_list,
    )


if __name__ == "__main__":
    main()
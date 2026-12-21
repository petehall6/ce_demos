import os
import shutil
from pathlib import Path

import pandas as pd
import streamlit as st
from openpyxl import load_workbook
from openpyxl.styles import Font, Border

# =============================================================================
# CONFIGURATION (site-specific placeholders)
# =============================================================================
NGS_MAIN_DIR = Path('/path/to/NGS_results')  # root folder: <NGS_MAIN_DIR>/<MMDDYY>/joined/<amplicon_id>/
PLATE_PREFIX = 'Lab-Plate-'                  # prefix used in the core's plate IDs
PROJECT_COLUMN = 'Project #'                 # project number column in the SRM export

st.set_page_config(
    page_title='🧙‍♂️ Well Wizard 🧙‍♂️ ',
    layout='wide',
    initial_sidebar_state='expanded',
)


def load_file(file_key, title, session_key):
    upload_excel = st.file_uploader(f'Upload {title} Excel File', type=['xlsx', 'xls'])

    if st.session_state[session_key] is not None:
        st.session_state[session_key] = None

    # Load
    if upload_excel is not None:
        if file_key == 'index_df':
            df = pd.read_excel(upload_excel, engine='openpyxl', header=1)
            df.fillna('', inplace=True)
            df = df.rename(columns={'Sample': 'Plate Name'})
            use_cols = ['Plate', 'Plate Name']
            df = df[use_cols]
            plate_nums = df['Plate'].astype(str).str.extract(r'(\d+)', expand=False).fillna('0').str.zfill(2)
            df['Plate'] = PLATE_PREFIX + plate_nums
            st.session_state[session_key] = df
            st.success(f'{file_key} file uploaded successfully!')
        elif file_key == 'user_plate_map_df':
            df = pd.read_excel(upload_excel, engine='openpyxl')
            df = df.dropna(subset=['Sample'])
            df.fillna('', inplace=True)
            st.session_state[session_key] = df
            st.success(f'{file_key} file uploaded successfully!')
        elif file_key == 'srm_df':
            df = pd.read_excel(upload_excel, engine='xlrd')
            df.fillna('', inplace=True)
            use_cols = [
                'Principal Investigator',
                'Requested By',
                PROJECT_COLUMN,
                'Gene Name/Gene ID',
                'SRM Order #',
            ]
            df = df[use_cols]
            df['SRM Order #'] = df['SRM Order #'].astype(str)
            st.session_state[session_key] = df
            st.success(f'{file_key} file uploaded successfully!')

    return None


def find_crispy(ngs_date, project_number):
    """Return the amplicon (crispy) result folders in a run that belong to a project."""
    crispy_list = []

    joined_dir = Path(NGS_MAIN_DIR / ngs_date / 'joined')

    with os.scandir(joined_dir) as entries:
        for entry in entries:
            if entry.is_dir() and project_number in entry.name:
                crispy_list.append(entry.name)

    return crispy_list


def find_result_file(target_dir, crispy):
    target_list = []

    st.write(f"Searching for result files in: {target_dir} with CRISPY: {crispy}")

    with os.scandir(target_dir) as directory:
        for file_entry in directory:
            if file_entry.is_file() and crispy in file_entry.name and file_entry.name.endswith('.csv'):
                target_list.append(file_entry.name)

    target_df = pd.DataFrame(target_list, columns=['Result_Files'])

    return target_df


def rename_results_file(results_file, combined_df):
    """Label a results CSV with end-user sample names and save it as an Excel file."""
    results_df = pd.read_csv(results_file)

    naming_df = combined_df[['Plate', 'Core_Well_Number', 'End_User_Sample_Name']].copy()
    # Zero-pad well IDs (A1 -> A01) to match the pipeline's sample naming.
    naming_df['Core_Well_Number'] = (
        naming_df['Core_Well_Number'].str[0] + naming_df['Core_Well_Number'].str[1:].str.zfill(2)
    )

    naming_df['Name'] = naming_df['Plate'] + '-' + naming_df['Core_Well_Number']

    final_df = naming_df[['Name', 'End_User_Sample_Name']].copy()
    final_df = final_df.rename(columns={'End_User_Sample_Name': 'Sample'})

    results_df_data = results_df.drop(columns=['Sample'], errors='ignore')

    final_df = final_df.merge(results_df_data, on='Name', how='left')

    cols = ['Name', 'Sample'] + [col for col in final_df.columns if col not in ['Name', 'Sample']]
    final_df = final_df[cols]

    # Samples with no sequencing result are marked NA (cast to object so numeric columns accept text).
    final_df = final_df.astype(object).fillna('NA')

    clean_name = results_file.with_suffix('.xlsx')

    final_df.to_excel(clean_name, index=False, engine='openpyxl')
    wb = load_workbook(clean_name)
    ws = wb.active

    for cell in ws[1]:
        cell.font = Font(bold=False)
        cell.border = Border()

    wb.save(clean_name)

    return final_df


# Returns date object
col_date, col_spacer = st.columns([1, 9])
with col_date:
    ngs_select = st.date_input('Select NGS Date: ', format='MM/DD/YYYY')

ngs_date = ngs_select.strftime('%m%d%y')

# Initialize session state values
if 'index_df' not in st.session_state:
    st.session_state['index_df'] = None

if 'user_plate_map_df' not in st.session_state:
    st.session_state['user_plate_map_df'] = None

if 'srm_df' not in st.session_state:
    st.session_state['srm_df'] = None

if 'combined_df' not in st.session_state:
    st.session_state['combined_df'] = None

if 'naming_df' not in st.session_state:
    st.session_state['naming_df'] = None

if 'requester_initials' not in st.session_state:
    st.session_state['requester_initials'] = None

if 'srm_number' not in st.session_state:
    st.session_state['srm_number'] = None

if 'target_directory' not in st.session_state:
    st.session_state['target_directory'] = None

if 'crispy_list' not in st.session_state:
    st.session_state['crispy_list'] = None

if 'find_targets' not in st.session_state:
    st.session_state['find_targets'] = False

if 'target_df' not in st.session_state:
    st.session_state['target_df'] = None

if 'final_df' not in st.session_state:
    st.session_state['final_df'] = None

if 'project_number' not in st.session_state:
    st.session_state['project_number'] = None

# Sidebar file uploads
with st.sidebar:
    st.header('Upload Files')

    index_df = load_file(
        title='Index Details',
        file_key='index_df',
        session_key='index_df'
    )

    user_plate_map_df = load_file(
        title='End User Plate Map',
        file_key='user_plate_map_df',
        session_key='user_plate_map_df',
    )

    srm_df = load_file(
        title='SRM Export',
        file_key='srm_df',
        session_key='srm_df'
    )

# Main Body Display
st.subheader(
    'Upload Index Details, End User Plate Map, and SRM Export Files in the side bar to begin.'
)

# Index DataFrame
if st.session_state['index_df'] is not None:
    st.subheader('Index Table:')

    if 'Selected' not in st.session_state['index_df'].columns:
        last_col = st.session_state['index_df'].shape[1]
        st.session_state['index_df'].insert(last_col, 'Selected', False)

    column_config = {
        'Selected': st.column_config.CheckboxColumn(
            'Select',
            help='Select rows for processing',
            default=False,
        ),
    }

    index_df_display = st.data_editor(
        st.session_state['index_df'],
        num_rows='dynamic',
        key='index_data_editor',
        column_config=column_config,
        use_container_width=True,
    )

# End User Plate Map DataFrame
if st.session_state['user_plate_map_df'] is not None:
    st.subheader('End User Plate Map Table:')

    st.session_state['user_plate_map_df'] = st.session_state['user_plate_map_df'].dropna(subset=['Sample'])

    column_config = None
    if 'Selected' not in st.session_state['user_plate_map_df'].columns:
        last_col = st.session_state['user_plate_map_df'].shape[1]
        st.session_state['user_plate_map_df'].insert(last_col, 'Selected', True)
        column_config = {
            'Selected': st.column_config.CheckboxColumn(
                'Select',
                help='Select rows for processing',
                default=True,
            ),
        }

    user_plate_map_df_display = st.data_editor(
        st.session_state['user_plate_map_df'],
        num_rows='dynamic',
        key='user_plate_map_editor',
        column_config=column_config,
        use_container_width=True,
    )

# SRM Export DataFrame
if st.session_state['srm_df'] is not None:
    st.subheader('SRM Export Table:')

    if 'Selected' not in st.session_state['srm_df'].columns:
        last_col = st.session_state['srm_df'].shape[1]
        st.session_state['srm_df'].insert(last_col, 'Selected', False)

    column_config = {
        'Selected': st.column_config.CheckboxColumn(
            'Select',
            help='Select rows for processing',
            default=False,
        ),
    }

    srm_df_display = st.data_editor(
        st.session_state['srm_df'],
        num_rows='dynamic',
        key='srm_data_editor',
        column_config=column_config,
        use_container_width=True,
    )

# Create Naming Table
if st.session_state['index_df'] is not None and st.session_state['user_plate_map_df'] is not None:
    if st.button('Create Naming Table'):
        if st.session_state['srm_df'] is None:
            st.error('Upload an SRM Export before creating the naming table.')
            st.stop()

        st.toast('Creating Naming Table... This may take a few moments.')
        index_df = index_df_display.copy()
        user_plate_map_df = user_plate_map_df_display.copy()
        srm_df = srm_df_display.copy()
        srm_df = srm_df[srm_df['Selected']].reset_index(drop=True)

        if len(srm_df) == 0:
            st.error('Select one SRM row.')
            st.stop()

        if len(srm_df) > 1:
            st.error('Select only one SRM row.')
            st.stop()

        selected_srm = srm_df.iloc[0]

        # "Last, First" -> "FL"
        requester_name = selected_srm['Requested By']
        requester_initials = ''.join(reversed([name[0] for name in requester_name.split(', ')])).upper()

        index_df = index_df[index_df['Selected']].reset_index(drop=True)
        index_df = index_df[['Plate', 'Plate Name', 'Selected']]

        user_plate_map_df = user_plate_map_df[user_plate_map_df['Selected']].reset_index(drop=True)

        combined_df = pd.concat([index_df, user_plate_map_df], ignore_index=True)

        project_number = selected_srm[PROJECT_COLUMN]
        crispy_list = find_crispy(ngs_date, project_number)
        st.session_state['crispy_list'] = crispy_list

        max_cols = combined_df.shape[1]

        combined_df.insert(max_cols - 3, 'Project_Number', project_number)
        combined_df.insert(max_cols - 2, 'Core_Well_Number', '')
        combined_df.insert(max_cols, 'SRM#', selected_srm['SRM Order #'])

        combined_df.drop(columns=['Selected'], inplace=True)

        # Carry plate and order details down to every sample row.
        combined_df['Plate'] = combined_df['Plate'].ffill()
        combined_df['Plate Name'] = combined_df['Plate Name'].ffill()
        combined_df['SRM#'] = combined_df['SRM#'].ffill()
        # Drop the final hyphen before the plate number to match pipeline sample names.
        combined_df['Plate'] = combined_df['Plate'].astype(str).str.replace(
            r'-(\d+)$',
            r'\1',
            regex=True,
        )

        combined_df.rename(
            columns={
                'Plate Name': 'Plate_Name',
                'Well': 'End_User_Well',
                'Sample': 'End_User_Sample_Name',
            },
            inplace=True,
        )

        combined_df = combined_df[
            [
                'Plate',
                'Plate_Name',
                'End_User_Well',
                'End_User_Sample_Name',
                'Project_Number',
                'Core_Well_Number',
                'SRM#',
            ]
        ]

        # The first row is the plate header row from the index file.
        combined_df = combined_df.iloc[1:].reset_index(drop=True)

        # Save states
        st.session_state['requester_initials'] = requester_initials
        st.session_state['combined_df'] = combined_df
        st.session_state['project_number'] = project_number

# Display Naming Table
if st.session_state['combined_df'] is not None:
    st.subheader('Sample Naming Table:')

    project_number = st.session_state.get('project_number')

    if 'CRISPY' not in st.session_state['combined_df'].columns and project_number is not None:
        last_col = st.session_state['combined_df'].shape[1]
        st.session_state['combined_df'].insert(last_col - 1, 'CRISPY', project_number)

    column_config = {
        'CRISPY': st.column_config.SelectboxColumn(
            'CRISPY',
            options=st.session_state.get('crispy_list') or [],
            help='Select CRISPY Directory',
        ),
    }

    combined_df_display = st.data_editor(
        st.session_state['combined_df'],
        num_rows='dynamic',
        key='combined_data_editor',
        column_config=column_config,
        use_container_width=True,
    )

# Find Target Files
if st.session_state['combined_df'] is not None:
    if st.button('Find Result Files'):
        naming_df = combined_df_display.copy()

        # Find rows with empty cells and display an error
        empty_mask = naming_df.map(lambda value: isinstance(value, str) and value.strip() == '').any(axis=1)
        empty_rows = naming_df.index[empty_mask].tolist()

        row_string = ', '.join(str(row) for row in empty_rows)

        if empty_rows:
            st.error(f'Check rows: {row_string}')
            st.write(naming_df.loc[empty_rows])
        else:
            crispy = naming_df['CRISPY'].iloc[0]
            srm_number = naming_df['SRM#'].iloc[0]

            ngs_date_dir = NGS_MAIN_DIR / ngs_date
            ngs_target_dir = ngs_date_dir / 'joined' / crispy

            target_crispy_df = find_result_file(ngs_target_dir, crispy)

            st.session_state['srm_number'] = srm_number
            st.session_state['target_directory'] = ngs_target_dir
            st.session_state['target_df'] = target_crispy_df
            st.session_state['find_targets'] = True

# Target Table
if st.session_state['find_targets']:
    st.subheader('Target Result Files:')

    if st.session_state['target_df'] is not None:
        if 'Selected' not in st.session_state['target_df'].columns:
            st.session_state['target_df'].insert(1, 'Selected', False)

        column_config = {
            'Selected': st.column_config.CheckboxColumn(
                'Select',
                help='Select rows for processing',
                default=False,
            ),
        }

        target_df_display = st.data_editor(
            st.session_state['target_df'],
            num_rows='dynamic',
            key='target_data_editor',
            column_config=column_config,
            use_container_width=True,
        )

# Name Target File
if st.session_state['target_df'] is not None:
    if st.button('Name Selected Result Files'):
        target_file_df = target_df_display.copy()

        selected_count = target_file_df['Selected'].sum()
        if selected_count == 1:
            selected_file = target_file_df.loc[target_file_df['Selected'], 'Result_Files'].values[0]
            st.write(f'Naming selected file: {selected_file}')
        elif selected_count == 0:
            st.error('No files selected. Please select at least one file to name.')
            st.stop()
        elif selected_count > 1:
            st.error('Multiple files selected. Please select only one file to name at a time.')
            st.stop()

        ngs_target_dir = st.session_state['target_directory']
        requester_initials = st.session_state['requester_initials']
        srm_number = st.session_state['srm_number']

        original_results_file = ngs_target_dir / selected_file
        new_name = f"{selected_file.replace('.csv', '')}_SRM{srm_number}_{requester_initials}.csv"
        new_results_file = ngs_target_dir / new_name
        # Work on a copy so the original pipeline output is never modified
        shutil.copy(original_results_file, new_results_file)

        combined_df = combined_df_display.copy()
        renamed_df = rename_results_file(new_results_file, combined_df)
        # Remove the temporary csv copy
        os.remove(new_results_file)
        st.session_state['final_df'] = renamed_df

        st.success(f'Renamed file saved as: {new_results_file.with_suffix(".xlsx")}')

        final_df_display = st.dataframe(
            st.session_state['final_df'],
            use_container_width=True,
            hide_index=True,
        )

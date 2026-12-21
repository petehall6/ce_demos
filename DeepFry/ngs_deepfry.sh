#!/bin/bash
#
# ngs_deepfry.sh - orchestrates the DeepFry amplicon NGS pipeline on an LSF cluster.
#
# Usage: bash ngs_deepfry.sh <sequencing_run_dir> <run_date> [testing]
#   e.g. bash ngs_deepfry.sh run_163412_amplicon 032318
#
# NOTE: Paths, project names, and email addresses below are placeholders.
#       Replace them with site-specific values before running.

# =============================================================================
# CONFIGURATION (site-specific placeholders)
# =============================================================================
SEQ_CORE_DIR='/path/to/sequencing_core/runs'      # where raw fastq.gz runs are delivered
SHARED_NGS_DIR='/path/to/shared_drive/NGS'        # per-run amplicon definition scripts; results copied back here
PROGRAM_DIR='/path/to/deepfry'                    # core pipeline scripts (this repository)
HELPER_DIR='/path/to/deepfry_helpers'             # omitted helper scripts (read joining, prep wrapper, email templates)
PLOT_SCRIPTS_DIR='/path/to/plotting_scripts'      # omitted post-run visualization scripts
SCRATCH_DIR='/path/to/scratch/deepfry'            # shared scratch workspace
ANALYSIS_ROOT='/path/to/analysis'                 # long-term analysis storage

LSF_PROJECT='your_lsf_project'                    # LSF project name for bsub -P
NOTIFY_LIST='team-list@example.org'               # comma-separated recipients for run notifications
TEST_EMAIL='testing@example.org'                 # receives debugging / testing notifications

# =============================================================================
# DERIVED PATHS
# =============================================================================
seq_run_dir=$SEQ_CORE_DIR'/'$1
ANALYSIS_DIR=$ANALYSIS_ROOT'/'$2
date_dir=$SCRATCH_DIR'/'$2
run_ngs_dir=$SHARED_NGS_DIR'/'$2
fastq_dir=$date_dir'/fastq'
joined_dir=$fastq_dir'/joined'
log_dir=$joined_dir'/logs'


echo
echo
echo ' -=INITIALIZE PROGRAM=-'

# Check number of args provided to ensure there is a sequencing run dir and a date,
# with an optional third testing flag.
if [[ $# -lt 2 || $# -gt 3 ]] ;
    then
        echo "Error- Incorrect number of arguments applied"
        echo "Abort (usage: bash ngs_deepfry.sh <sequencing_run_dir> <date> [testing])"
        exit 1
fi

TESTING_MODE=false
if [[ $# -eq 3 ]]; then
    if [[ "$3" == "testing" ]]; then
        TESTING_MODE=true
    else
        echo "Error- Third argument must be 'testing' if provided"
        echo "Abort (usage: bash ngs_deepfry.sh <sequencing_run_dir> <date> [testing])"
        exit 1
    fi
fi

if $TESTING_MODE; then
    START_EMAIL_RECIPIENTS="$TEST_EMAIL"
    DONE_EMAIL_RECIPIENTS="$TEST_EMAIL"
    DONE_EMAIL_JOB="email_wait"
    DONE_EMAIL_LOG="$log_dir/email_wait.log"
else
    START_EMAIL_RECIPIENTS="$NOTIFY_LIST"
    DONE_EMAIL_RECIPIENTS="$NOTIFY_LIST"
    DONE_EMAIL_JOB="email_done"
    DONE_EMAIL_LOG="$log_dir/email_done.log"
fi

#Check if scratch directory is present. make if not.
if [ ! -d "$SCRATCH_DIR" ]; then
    echo "Scratch directory not found. Making scratch directory at: $SCRATCH_DIR"
    mkdir -p $SCRATCH_DIR
    chmod 775 $SCRATCH_DIR
    chmod g+s $SCRATCH_DIR
    setfacl -d -m u::rwx,g::rwx,o::r-x $SCRATCH_DIR
else
    echo "Scratch directory found at: $SCRATCH_DIR"
fi

cd $SCRATCH_DIR

# Make DIRECTORIES if not already there
mkdir -p $date_dir
mkdir -p $fastq_dir
mkdir -p $joined_dir
mkdir -p $log_dir
mkdir -p $ANALYSIS_DIR
mkdir -p $ANALYSIS_DIR/fastq

cd $fastq_dir

echo 'log directory is:'
echo "   $log_dir"

echo 'data dir is:'
echo "   $date_dir"
echo 'Emailing team that NGS is being worked on'

# Copy clone checkers and accessory python files to joined directory
cp $PROGRAM_DIR/clone_check_main.py $joined_dir
cp $PROGRAM_DIR/clone_check_main_multi.py $joined_dir
cp $PROGRAM_DIR/clone_check_main_multi_all_indels.py $joined_dir
cp $PROGRAM_DIR/clone_check_main_barcodes_v2.py $joined_dir
cp $PROGRAM_DIR/deep_fry.py $joined_dir

# Initialization Email

mail -s "NGS analysis from $2 is now on the way. Amplicon: $1" $START_EMAIL_RECIPIENTS < $HELPER_DIR/start_email.txt

echo 'Copy python files from:'
echo "   $run_ngs_dir"
echo 'joined dir is:'
echo "   $joined_dir"
bsub -P $LSF_PROJECT -J pycopy -o $log_dir/pycopy.log -R "rusage[mem=1000]" -q priority -K "cp -u $run_ngs_dir/*.py $joined_dir"

#copy zipped files from sequencing core to cluster dir
echo 'Copying files FROM:'
echo "   $seq_run_dir"
echo " TO:"
echo "   $fastq_dir"


echo 'Copying fastq files'

#archiving que has better bandwidth and transfer speeds. using tar to compress files to move faster
bsub -P $LSF_PROJECT -J gz_copy -o $log_dir/gz_copy.log -R "rusage[mem=2000]" -q heavy_io "tar -C $seq_run_dir -cf - \$(find $seq_run_dir -maxdepth 1 -name '*.gz' -printf '%f\n') | tar -C $fastq_dir/ -xf -"
find $fastq_dir -size 1 -delete

#pigz allows for multiple threads to unzip files at once. 8 threads total, 4 files at a time, 2 threads per file.
bsub -P $LSF_PROJECT -J gz_unzip -o $log_dir/gz_unzip.log -n 8 -R "rusage[mem=400] span[hosts=1]" -q standard -w 'ended("gz_copy")' -K "find $fastq_dir -name '*.gz' -print0 | xargs -0 -P 4 -I {} pigz -d -p 2 {}"
echo 'unzipping...'


echo 'Joining files with PEAR'
# Join all fastq files via PEAR in bsub, wait until done before continuing
bash $HELPER_DIR/join_all_batch.sh $fastq_dir

# Prep python files by changing replacing spaces w/ _, changing paths where appropriate, and adding all of the files to program_list.
echo 'Prepping Python files for deepfry'


# Keep the prep step because it still normalizes the generated crispy metadata files.
bsub -o $log_dir/prep.log -P $LSF_PROJECT -R "rusage[mem=200]" -J prep -w 'ended("pear_*")' -K "bash $HELPER_DIR/prep_for_deepfry.sh $joined_dir"

# Remove unused files.
bsub -o $log_dir/rm_all.log -P $LSF_PROJECT -R "rusage[mem=200]" -J rm_all -w 'ended("prep")' "rm $joined_dir/*.unassembled* && rm $joined_dir/*discarded*"


echo 'Submit programs for deep fry'
#email notificiation
bsub -o $log_dir/email_deepfry_start.log -P $LSF_PROJECT -J email_deepfry_start -w 'ended("rm_all")' -R "rusage[mem=100]" mail -s "starting deepfry" $TEST_EMAIL

bsub -o $log_dir/deepfry.log -e $log_dir/run_all.err -J deepfry -P $LSF_PROJECT -q priority -n 4 -R "rusage[mem=8000] span[hosts=1]" -K "cd $joined_dir && python deep_fry.py $joined_dir"

#email notification
bsub -o $log_dir/email_deepfry_end.log -P $LSF_PROJECT -J email_deepfry_end -w 'ended("deepfry")' -R "rusage[mem=100]" mail -s "finished deepfry" $TEST_EMAIL

# Copy over files for Indel visualization
cp -u $PLOT_SCRIPTS_DIR/NGS_summary_bar_plot_v2*.py $joined_dir/

# Copy over files for all_indels_barplot to replace the previous orange bar plot program
cp -u $PLOT_SCRIPTS_DIR/all_indels_barplot.py $joined_dir/


echo "Renaming Files"
#rename the fastq and assembled files with current NGS date
bsub -P $LSF_PROJECT -o $log_dir/rename_fastq.log -J rename_fastq -R "rusage[mem=1000] span[hosts=1]" -w 'ended("email_deepfry_end")' -K -q priority "rename  .fastq _$2.fastq  $fastq_dir/*.fastq"
bsub -P $LSF_PROJECT -o $log_dir/rename_assembled.log -J rename_assembled -R "rusage[mem=1000] span[hosts=1]" -w 'ended("rename_fastq")' -K -q priority "rename .assembled _$2.assembled  $joined_dir/*.assembled.fastq"


#Copies results separately to the shared drive, then to the analysis directory on the cluster.
echo "Copying files to shared drive"
# copy the joined directory as a whole into run_ngs_dir.
bsub -o "$log_dir/shared-cp.log" -P $LSF_PROJECT -J copy_shared -w 'ended("rename_assembled")' -q archiving -R "rusage[mem=3000]" -K "tar -C \"$fastq_dir\" -cf - joined | tar -C \"$run_ngs_dir/\" -xf -"

mkdir $run_ngs_dir/joined/Barplots_to_be_run

#Remove DEEP FRY JSON parses files from shared drive but keep on cluster
rm $run_ngs_dir/joined/*.out
rm $run_ngs_dir/joined/*.err
rm $run_ngs_dir/joined/*.json


echo "Sending email to everyone"
bsub -o $DONE_EMAIL_LOG -P $LSF_PROJECT -J $DONE_EMAIL_JOB -w 'ended("copy_shared")' -R "rusage[mem=1000]" mail -s "NGS from $2 has finished running" $DONE_EMAIL_RECIPIENTS


echo "Moving files to analysis directory"

#Copy to analysis folder done after shared drive to speed up user access
bsub -o "$log_dir/analysis_dir_cp.log" -P $LSF_PROJECT -J copy_analysis -q archiving -R "rusage[mem=3000]" -K "cd \"$fastq_dir\" && tar -cf - joined/ | tar -C \"$ANALYSIS_DIR/fastq\" -xf -"
bsub -o $log_dir/email_analysis.log -P $LSF_PROJECT -J email_analysis -w 'ended("copy_analysis")' -R "rusage[mem=1000]" mail -s "copied to analysis folder" $TEST_EMAIL
echo 'ended'

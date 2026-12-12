% RUN_ALL_PIPELINE Execute the full Smart OPD MATLAB analytics, ML, and chart pipeline.
clc;
fprintf('=== Starting Smart OPD MATLAB Pipeline ===\n');

thisDir = fileparts(mfilename('fullpath'));
csvPath = fullfile(fileparts(thisDir), 'data', 'opd_patient_data.csv');
outputsDir = fullfile(thisDir, 'outputs');

[rawTable, auditReport] = import_opd_data(csvPath);
[procTable, prepMeta] = preprocess_opd(rawTable);
analytics = analyze_opd(procTable, fullfile(outputsDir, 'opd_analytics.json'));
modelBundle = train_model(procTable, prepMeta, outputsDir);
generate_visualizations(procTable, analytics, modelBundle);

fprintf('=== Smart OPD MATLAB Pipeline Completed ===\n');

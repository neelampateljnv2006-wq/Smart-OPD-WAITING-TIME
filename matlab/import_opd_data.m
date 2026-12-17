function [rawTable, auditReport] = import_opd_data(csvPath)
% IMPORT_OPD_DATA Load and audit the raw OPD operational CSV dataset.
%   [rawTable, auditReport] = import_opd_data(csvPath) reads the CSV file,
%   inspects columns, missing values, duplicates, date ranges, and verifies
%   waiting-time arithmetic consistency.

    if nargin < 1 || isempty(csvPath)
        thisDir = fileparts(mfilename('fullpath'));
        csvPath = fullfile(fileparts(thisDir), 'data', 'opd_patient_data.csv');
    end

    if ~isfile(csvPath)
        error('SmartOPD:FileNotFound', 'OPD CSV dataset not found at: %s', csvPath);
    end

    opts = detectImportOptions(csvPath, 'TextType', 'string');
    opts = setvartype(opts, {'patient_id', 'visit_date', 'day_of_week', 'department', ...
        'doctor_name', 'registration_type', 'payment_type', 'checkin_time', ...
        'doctor_entry_time', 'exit_time', 'is_peak_hour', 'patient_satisfied', ...
        'Shift', 'Wait_Flag', 'Bottleneck_Source', 'Wait_Bucket'}, 'string');

    rawTable = readtable(csvPath, opts);

    auditReport = struct();
    auditReport.totalRecords = height(rawTable);
    auditReport.totalColumns = width(rawTable);
    auditReport.columnNames = rawTable.Properties.VariableNames;

    % Check missing values per column
    missingCounts = struct();
    for c = 1:width(rawTable)
        colName = rawTable.Properties.VariableNames{c};
        colData = rawTable.(colName);
        if isstring(colData)
            nMiss = sum(ismissing(colData) | strlength(strtrim(colData)) == 0);
        else
            nMiss = sum(ismissing(colData));
        end
        missingCounts.(colName) = nMiss;
    end
    auditReport.missingValues = missingCounts;

    % Check duplicates
    [~, uniqueIdx] = unique(rawTable.patient_id, 'stable');
    auditReport.duplicatePatientIDs = height(rawTable) - numel(uniqueIdx);
    [~, uniqueRowIdx] = unique(rawTable, 'rows', 'stable');
    auditReport.duplicateRows = height(rawTable) - numel(uniqueRowIdx);

    % Verify wait time arithmetic: registration_delay_mins + doctor_wait_mins == total_wait_mins
    calcWait = rawTable.registration_delay_mins + rawTable.doctor_wait_mins;
    auditReport.waitFormulaExactMatches = sum(abs(calcWait - rawTable.total_wait_mins) < 1e-6);

    fprintf('[import_opd_data] Loaded %d records (%d columns) from %s\n', ...
        auditReport.totalRecords, auditReport.totalColumns, csvPath);
    fprintf('[import_opd_data] Duplicate Patient IDs: %d | Duplicate Rows: %d | Wait Formula Matches: %d\n', ...
        auditReport.duplicatePatientIDs, auditReport.duplicateRows, auditReport.waitFormulaExactMatches);
end

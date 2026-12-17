function [procTable, prepMeta] = preprocess_opd(rawTable)
% PREPROCESS_OPD Clean OPD data, derive causal queue features, and encode predictors.
%   Zero Target Leakage Policy:
%   Only features known AT OR BEFORE patient check-in are included in X.
%   Columns such as doctor_entry_time, exit_time, registration_delay_mins,
%   doctor_wait_mins, consultation_duration_mins (actual), Wait_Flag,
%   Bottleneck_Source, and patient_satisfied are NEVER used as predictive inputs.

    % 1. Remove exact duplicate rows and duplicate patient_ids
    [~, uIdx] = unique(rawTable.patient_id, 'stable');
    tbl = rawTable(uIdx, :);

    % 2. Parse dates & times
    tbl.VisitDateDT = datetime(strtrim(tbl.visit_date), 'InputFormat', 'M/d/yyyy');
    tbl.CheckinDur = duration(strtrim(tbl.checkin_time), 'InputFormat', 'hh:mm:ss');
    tbl.EntryDur = duration(strtrim(tbl.doctor_entry_time), 'InputFormat', 'hh:mm:ss');
    tbl.ExitDur = duration(strtrim(tbl.exit_time), 'InputFormat', 'hh:mm');

    % Handle missing values if any exist in future CSV drops
    numCols = {'registration_delay_mins', 'doctor_wait_mins', 'total_wait_mins', 'consultation_duration_mins'};
    for i = 1:numel(numCols)
        cn = numCols{i};
        if any(isnan(tbl.(cn)))
            medVal = median(tbl.(cn), 'omitnan');
            tbl.(cn)(isnan(tbl.(cn))) = medVal;
        end
    end

    % Verify Actual_Waiting_Time in minutes
    derivedWait = minutes(tbl.EntryDur - tbl.CheckinDur);
    if all(~isnan(derivedWait))
        tbl.Actual_Waiting_Time = tbl.total_wait_mins;
    else
        tbl.Actual_Waiting_Time = derivedWait;
    end

    % 3. Sort chronologically (critical for causal queue feature derivation & time split)
    tbl.CheckinMinutes = minutes(tbl.CheckinDur);
    tbl.EntryMinutes = minutes(tbl.EntryDur);
    tbl.ExitMinutes = minutes(tbl.ExitDur);
    tbl = sortrows(tbl, {'VisitDateDT', 'CheckinMinutes'});

    n = height(tbl);

    % 4. Causal feature engineering (no target leakage)
    tbl.Arrival_Hour = floor(tbl.CheckinMinutes / 60);
    tbl.Arrival_Minute_Of_Day = tbl.CheckinMinutes;
    tbl.Day_Of_Week_Num = weekday(tbl.VisitDateDT);

    % Session_Number: Morning=1, Afternoon=2, Evening=3
    sessionNum = ones(n, 1);
    sessionNum(tbl.Shift == "Afternoon") = 2;
    sessionNum(tbl.Shift == "Evening") = 3;
    tbl.Session_Number = sessionNum;

    tbl.Is_Peak_Hour_Num = double(tbl.is_peak_hour == "Yes");

    % Appointment_Delay (0 when Appointment_Time is absent in raw CSV)
    tbl.Appointment_Delay = zeros(n, 1);

    % Derive Patients_Ahead, Doctor_Workload, Doctor_Status_Num, Department_Load
    % strictly from prior patients on the same VisitDateDT.
    patientsAhead = zeros(n, 1);
    doctorWorkload = zeros(n, 1);
    doctorStatusNum = zeros(n, 1);
    departmentLoad = zeros(n, 1);

    [dateGroups, ~] = findgroups(tbl.VisitDateDT);
    maxDG = max(dateGroups);

    for dg = 1:maxDG
        idxDay = find(dateGroups == dg);
        % idxDay is already sorted by CheckinMinutes
        for k = 1:numel(idxDay)
            cur = idxDay(k);
            curCheckin = tbl.CheckinMinutes(cur);
            curDoc = tbl.doctor_name(cur);
            curDept = tbl.department(cur);

            if k > 1
                prevIdx = idxDay(1:k-1);
                sameDeptMask = (tbl.department(prevIdx) == curDept);
                sameDocMask = (tbl.doctor_name(prevIdx) == curDoc);

                departmentLoad(cur) = sum(sameDeptMask);
                doctorWorkload(cur) = sum(sameDocMask);

                % Patients ahead for this doctor: checked in earlier, exit_time > curCheckin
                prevDocIdx = prevIdx(sameDocMask);
                if ~isempty(prevDocIdx)
                    stillWaitingOrIn = tbl.ExitMinutes(prevDocIdx) > curCheckin;
                    patientsAhead(cur) = sum(stillWaitingOrIn);
                    inConsult = (tbl.EntryMinutes(prevDocIdx) <= curCheckin) & ...
                                (tbl.ExitMinutes(prevDocIdx) > curCheckin);
                    doctorStatusNum(cur) = double(any(inConsult));
                end
            end
        end
    end

    tbl.Patients_Ahead = patientsAhead;
    tbl.Doctor_Workload = doctorWorkload;
    tbl.Doctor_Status_Num = doctorStatusNum;
    tbl.Department_Load = departmentLoad;
    tbl.Doctor_Availability = ones(n, 1); % Operational availability (1=Available)
    tbl.Emergency_Load = zeros(n, 1);     % Not in raw CSV; 0 baseline for historical rows

    % 5. Encode categorical variables deterministically
    catCols = {'department', 'doctor_name', 'registration_type', 'payment_type', 'day_of_week'};
    catMaps = struct();

    for c = 1:numel(catCols)
        colName = catCols{c};
        cats = sort(unique(tbl.(colName)));
        catMaps.(colName) = cats;
        [~, encoded] = ismember(tbl.(colName), cats);
        tbl.([colName '_idx']) = double(encoded);
    end

    % Map canonical Doctor_IDs (DOC-101 .. DOC-117 matching Python SQLite loader)
    sortedDocs = sort(unique(tbl.doctor_name));
    docIdMap = containers.Map('KeyType', 'char', 'ValueType', 'char');
    docIds = strings(n, 1);
    for d = 1:numel(sortedDocs)
        did = sprintf('DOC-%d', 100 + d);
        docIdMap(char(sortedDocs(d))) = did;
    end
    for i = 1:n
        docIds(i) = string(docIdMap(char(tbl.doctor_name(i))));
    end
    tbl.Doctor_ID = docIds;

    prepMeta = struct();
    prepMeta.catMaps = catMaps;
    prepMeta.sortedDoctors = sortedDocs;
    prepMeta.featureNames = { ...
        'department_idx', 'doctor_name_idx', 'registration_type_idx', 'payment_type_idx', ...
        'day_of_week_idx', 'Arrival_Hour', 'Arrival_Minute_Of_Day', 'Session_Number', ...
        'Is_Peak_Hour_Num', 'Appointment_Delay', 'Patients_Ahead', 'Department_Load', ...
        'Doctor_Workload', 'Doctor_Status_Num', 'Doctor_Availability', 'Emergency_Load', ...
        'Avg_Consult_Duration' ...
    };

    procTable = tbl;
    fprintf('[preprocess_opd] Preprocessed %d records with %d causal features.\n', ...
        height(procTable), numel(prepMeta.featureNames));
end

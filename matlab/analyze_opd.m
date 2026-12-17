function analytics = analyze_opd(procTable, outJsonPath)
% ANALYZE_OPD Perform comprehensive OPD operational and waiting-time analytics.

    if nargin < 2 || isempty(outJsonPath)
        thisDir = fileparts(mfilename('fullpath'));
        outJsonPath = fullfile(thisDir, 'outputs', 'opd_analytics.json');
    end

    analytics = struct();
    analytics.totalPatients = height(procTable);
    analytics.avgWaitMins = round(mean(procTable.Actual_Waiting_Time), 2);
    analytics.medianWaitMins = round(median(procTable.Actual_Waiting_Time), 2);
    analytics.stdWaitMins = round(std(procTable.Actual_Waiting_Time), 2);
    analytics.avgConsultMins = round(mean(procTable.consultation_duration_mins), 2);
    analytics.delayAlertRatePct = round(100 * mean(procTable.Actual_Waiting_Time >= 60), 2);
    analytics.satisfactionRatePct = round(100 * mean(procTable.patient_satisfied == "Yes"), 2);

    % 1. Department-wise statistics
    depts = sort(unique(procTable.department));
    deptStats = repmat(struct('department', "", 'patientCount', 0, 'avgWaitMins', 0, ...
        'medianWaitMins', 0, 'avgConsultMins', 0, 'delayAlertPct', 0), numel(depts), 1);
    for i = 1:numel(depts)
        mask = procTable.department == depts(i);
        w = procTable.Actual_Waiting_Time(mask);
        cd = procTable.consultation_duration_mins(mask);
        deptStats(i).department = depts(i);
        deptStats(i).patientCount = sum(mask);
        deptStats(i).avgWaitMins = round(mean(w), 2);
        deptStats(i).medianWaitMins = round(median(w), 2);
        deptStats(i).avgConsultMins = round(mean(cd), 2);
        deptStats(i).delayAlertPct = round(100 * mean(w >= 60), 2);
    end
    analytics.departmentStats = deptStats;

    % 2. Hourly arrival patterns
    hours = (8:19)';
    hourlyStats = repmat(struct('hour', 0, 'arrivals', 0, 'avgWaitMins', 0), numel(hours), 1);
    for i = 1:numel(hours)
        mask = procTable.Arrival_Hour == hours(i);
        hourlyStats(i).hour = hours(i);
        hourlyStats(i).arrivals = sum(mask);
        if any(mask)
            hourlyStats(i).avgWaitMins = round(mean(procTable.Actual_Waiting_Time(mask)), 2);
        else
            hourlyStats(i).avgWaitMins = 0;
        end
    end
    analytics.hourlyStats = hourlyStats;

    % 3. Doctor workload statistics
    docs = sort(unique(procTable.doctor_name));
    docStats = repmat(struct('doctorName', "", 'doctorId', "", 'department', "", ...
        'patientCount', 0, 'avgWaitMins', 0, 'avgConsultMins', 0), numel(docs), 1);
    for i = 1:numel(docs)
        mask = procTable.doctor_name == docs(i);
        firstIdx = find(mask, 1, 'first');
        docStats(i).doctorName = docs(i);
        docStats(i).doctorId = procTable.Doctor_ID(firstIdx);
        docStats(i).department = procTable.department(firstIdx);
        docStats(i).patientCount = sum(mask);
        docStats(i).avgWaitMins = round(mean(procTable.Actual_Waiting_Time(mask)), 2);
        docStats(i).avgConsultMins = round(mean(procTable.consultation_duration_mins(mask)), 2);
    end
    analytics.doctorStats = docStats;

    % 4. Registration type & peak hour impact
    regTypes = sort(unique(procTable.registration_type));
    regStats = repmat(struct('registrationType', "", 'count', 0, 'avgWaitMins', 0, ...
        'avgRegDelayMins', 0), numel(regTypes), 1);
    for i = 1:numel(regTypes)
        mask = procTable.registration_type == regTypes(i);
        regStats(i).registrationType = regTypes(i);
        regStats(i).count = sum(mask);
        regStats(i).avgWaitMins = round(mean(procTable.Actual_Waiting_Time(mask)), 2);
        regStats(i).avgRegDelayMins = round(mean(procTable.registration_delay_mins(mask)), 2);
    end
    analytics.registrationStats = regStats;

    outDir = fileparts(outJsonPath);
    if ~isfolder(outDir)
        mkdir(outDir);
    end
    fid = fopen(outJsonPath, 'w', 'n', 'UTF-8');
    fprintf(fid, '%s', jsonencode(analytics, 'PrettyPrint', true));
    fclose(fid);
    fprintf('[analyze_opd] Saved analytical summary to %s\n', outJsonPath);
end

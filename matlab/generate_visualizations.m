function generate_visualizations(procTable, analytics, modelBundle, outDirs)
% GENERATE_VISUALIZATIONS Create publication-quality MATLAB analytics & ML charts.
%   Generates 8 PNG visualizations with unique department/series colors and
%   exports them to matlab/outputs and static/charts.

    thisDir = fileparts(mfilename('fullpath'));
    if nargin < 4 || isempty(outDirs)
        outDirs = { ...
            fullfile(thisDir, 'outputs'), ...
            fullfile(fileparts(thisDir), 'static', 'charts') ...
        };
    end
    for d = 1:numel(outDirs)
        if ~isfolder(outDirs{d}), mkdir(outDirs{d}); end
    end

    % Unique clinical palette (8 distinct high-contrast colors for 8 departments)
    deptPalette = [
        0.06, 0.46, 0.43;  % Cardiology - Deep Teal
        0.15, 0.39, 0.92;  % Dermatology - Cobalt Blue
        0.55, 0.36, 0.96;  % ENT - Violet
        0.02, 0.59, 0.41;  % General Medicine - Emerald
        0.86, 0.15, 0.47;  % Gynecology - Rose
        0.92, 0.35, 0.05;  % Neurology - Burnt Amber
        0.05, 0.65, 0.91;  % Orthopedics - Sky Cyan
        0.31, 0.27, 0.90;  % Pediatrics - Indigo
    ];

    saveAll = @(fig, fname) saveChartCopies(fig, fname, outDirs);

    %% 1. Average Waiting Time by Department
    fig = figure('Visible', 'off', 'Color', 'w', 'Position', [100 100 960 540]);
    depts = string({analytics.departmentStats.department});
    avgWaits = [analytics.departmentStats.avgWaitMins];
    [avgWaitsSorted, sIdx] = sort(avgWaits, 'descend');
    deptsSorted = depts(sIdx);
    colorsSorted = deptPalette(sIdx, :);

    b = bar(avgWaitsSorted, 'FaceColor', 'flat', 'EdgeColor', 'none', 'BarWidth', 0.62);
    b.CData = colorsSorted;
    hold on;
    yline(60, '--', 'Delay Alert Threshold (60 min)', 'Color', [0.85 0.15 0.15], ...
        'LineWidth', 1.6, 'LabelHorizontalAlignment', 'left', 'FontWeight', 'bold');
    for i = 1:numel(avgWaitsSorted)
        text(i, avgWaitsSorted(i) + 1.2, sprintf('%.1f min', avgWaitsSorted(i)), ...
            'HorizontalAlignment', 'center', 'FontWeight', 'bold', 'FontSize', 10, 'Color', [0.15 0.18 0.24]);
    end
    set(gca, 'XTick', 1:numel(deptsSorted), 'XTickLabel', deptsSorted, 'XTickLabelRotation', 20, ...
        'FontSize', 11, 'Box', 'off', 'YGrid', 'on', 'GridAlpha', 0.2);
    ylabel('Average Waiting Time (minutes)', 'FontWeight', 'bold', 'FontSize', 12);
    title('Average OPD Waiting Time by Department (n = 2,549)', 'FontWeight', 'bold', 'FontSize', 14);
    ylim([0 max(avgWaitsSorted) + 14]);
    saveAll(fig, 'dept_waiting_time.png');

    %% 2. Patient Arrivals by Hour
    fig = figure('Visible', 'off', 'Color', 'w', 'Position', [100 100 960 540]);
    hrs = [analytics.hourlyStats.hour];
    arr = [analytics.hourlyStats.arrivals];
    hrWait = [analytics.hourlyStats.avgWaitMins];

    yyaxis left;
    b2 = bar(hrs, arr, 0.65, 'FaceColor', [0.06 0.46 0.43], 'FaceAlpha', 0.85, 'EdgeColor', 'none');
    ylabel('Total Patient Arrivals', 'FontWeight', 'bold', 'FontSize', 12);
    set(gca, 'YColor', [0.06 0.46 0.43]);

    yyaxis right;
    plot(hrs, hrWait, '-o', 'Color', [0.92 0.35 0.05], 'LineWidth', 2.5, ...
        'MarkerFaceColor', [0.92 0.35 0.05], 'MarkerSize', 7);
    ylabel('Average Waiting Time (minutes)', 'FontWeight', 'bold', 'FontSize', 12);
    set(gca, 'YColor', [0.92 0.35 0.05]);

    xlabel('Check-in Hour of Day (24h)', 'FontWeight', 'bold', 'FontSize', 12);
    title('Hourly OPD Patient Arrival Pattern & Mean Waiting Time', 'FontWeight', 'bold', 'FontSize', 14);
    set(gca, 'XTick', hrs, 'FontSize', 11, 'Box', 'off', 'XGrid', 'on', 'YGrid', 'on', 'GridAlpha', 0.2);
    legend([b2], {'Patient Arrivals'}, 'Location', 'northwest');
    saveAll(fig, 'hourly_arrivals.png');

    %% 3. Waiting-Time Distribution
    fig = figure('Visible', 'off', 'Color', 'w', 'Position', [100 100 960 540]);
    wAll = procTable.Actual_Waiting_Time;
    histogram(wAll, 24, 'FaceColor', [0.15 0.39 0.92], 'FaceAlpha', 0.78, 'EdgeColor', 'w');
    hold on;
    xline(mean(wAll), '--', sprintf('Mean: %.1f min', mean(wAll)), ...
        'Color', [0.85 0.15 0.15], 'LineWidth', 2, 'FontWeight', 'bold');
    xline(median(wAll), ':', sprintf('Median: %.1f min', median(wAll)), ...
        'Color', [0.02 0.59 0.41], 'LineWidth', 2, 'FontWeight', 'bold', 'LabelVerticalAlignment', 'middle');
    xlabel('Total Waiting Time (minutes)', 'FontWeight', 'bold', 'FontSize', 12);
    ylabel('Patient Count', 'FontWeight', 'bold', 'FontSize', 12);
    title('Distribution of OPD Patient Waiting Times', 'FontWeight', 'bold', 'FontSize', 14);
    set(gca, 'FontSize', 11, 'Box', 'off', 'YGrid', 'on', 'GridAlpha', 0.2);
    saveAll(fig, 'wait_time_distribution.png');

    %% 4. Doctor Workload Analysis
    fig = figure('Visible', 'off', 'Color', 'w', 'Position', [100 100 960 580]);
    dNames = string({analytics.doctorStats.doctorName});
    dCounts = [analytics.doctorStats.patientCount];
    dWaits = [analytics.doctorStats.avgWaitMins];
    [dCountsS, idxD] = sort(dCounts, 'ascend');
    dNamesS = dNames(idxD);
    dWaitsS = dWaits(idxD);

    barh(dCountsS, 'FaceColor', [0.05 0.65 0.91], 'EdgeColor', 'none', 'BarWidth', 0.65);
    hold on;
    for i = 1:numel(dCountsS)
        text(dCountsS(i) + 2, i, sprintf('%d pts | %.1f min avg wait', dCountsS(i), dWaitsS(i)), ...
            'VerticalAlignment', 'middle', 'FontSize', 9.5, 'Color', [0.15 0.18 0.24]);
    end
    set(gca, 'YTick', 1:numel(dNamesS), 'YTickLabel', dNamesS, 'FontSize', 10, 'Box', 'off', 'XGrid', 'on', 'GridAlpha', 0.2);
    xlabel('Total Consultations Handled', 'FontWeight', 'bold', 'FontSize', 12);
    title('Doctor Workload Volume & Average Waiting Time', 'FontWeight', 'bold', 'FontSize', 14);
    xlim([0 max(dCountsS) + 65]);
    saveAll(fig, 'doctor_workload.png');

    %% 5. Consultation Duration Analysis
    fig = figure('Visible', 'off', 'Color', 'w', 'Position', [100 100 960 540]);
    dStats = analytics.departmentStats;
    cMeans = [dStats.avgConsultMins];
    deptsC = string({dStats.department});
    cStds = zeros(size(cMeans));
    for i = 1:numel(deptsC)
        cStds(i) = std(procTable.consultation_duration_mins(procTable.department == deptsC(i)));
    end
    b5 = bar(cMeans, 'FaceColor', 'flat', 'EdgeColor', 'none', 'BarWidth', 0.58);
    b5.CData = deptPalette;
    hold on;
    errorbar(1:numel(cMeans), cMeans, cStds, 'k.', 'LineWidth', 1.4, 'CapSize', 8);
    set(gca, 'XTick', 1:numel(deptsC), 'XTickLabel', deptsC, 'XTickLabelRotation', 20, ...
        'FontSize', 11, 'Box', 'off', 'YGrid', 'on', 'GridAlpha', 0.2);
    ylabel('Consultation Duration (minutes)', 'FontWeight', 'bold', 'FontSize', 12);
    title('Consultation Duration Analysis by Department (Mean \pm SD)', 'FontWeight', 'bold', 'FontSize', 14);
    ylim([0 max(cMeans + cStds) + 5]);
    saveAll(fig, 'consultation_duration.png');

    %% 6. Emergency & Peak Load Analysis
    fig = figure('Visible', 'off', 'Color', 'w', 'Position', [100 100 960 540]);
    regLabels = string({analytics.registrationStats.registrationType});
    regWaits = [analytics.registrationStats.avgWaitMins];
    peakWait = mean(procTable.Actual_Waiting_Time(procTable.is_peak_hour == "Yes"));
    offPeakWait = mean(procTable.Actual_Waiting_Time(procTable.is_peak_hour == "No"));

    subplot(1, 2, 1);
    b6a = bar(regWaits, 'FaceColor', 'flat', 'EdgeColor', 'none', 'BarWidth', 0.55);
    b6a.CData = [0.06 0.46 0.43; 0.15 0.39 0.92; 0.92 0.35 0.05];
    set(gca, 'XTick', 1:numel(regLabels), 'XTickLabel', regLabels, 'FontSize', 10.5, 'Box', 'off', 'YGrid', 'on');
    ylabel('Avg Waiting Time (min)', 'FontWeight', 'bold');
    title('Wait Time by Registration Channel', 'FontWeight', 'bold');
    ylim([0 max(regWaits) + 12]);
    for i = 1:numel(regWaits)
        text(i, regWaits(i) + 1.5, sprintf('%.1f m', regWaits(i)), 'HorizontalAlignment', 'center', 'FontWeight', 'bold');
    end

    subplot(1, 2, 2);
    b6b = bar([offPeakWait, peakWait], 'FaceColor', 'flat', 'EdgeColor', 'none', 'BarWidth', 0.5);
    b6b.CData = [0.02 0.59 0.41; 0.86 0.15 0.47];
    set(gca, 'XTick', [1 2], 'XTickLabel', {'Off-Peak Load', 'Peak Load (Surge)'}, 'FontSize', 10.5, 'Box', 'off', 'YGrid', 'on');
    ylabel('Avg Waiting Time (min)', 'FontWeight', 'bold');
    title('Peak Surge Impact on Wait Time', 'FontWeight', 'bold');
    ylim([0 max([offPeakWait peakWait]) + 12]);
    text(1, offPeakWait + 1.5, sprintf('%.1f m', offPeakWait), 'HorizontalAlignment', 'center', 'FontWeight', 'bold');
    text(2, peakWait + 1.5, sprintf('%.1f m', peakWait), 'HorizontalAlignment', 'center', 'FontWeight', 'bold');

    sgtitle('Operational Channel & Surge Load Analysis (Emergency Baseline = 0 in CSV)', 'FontWeight', 'bold', 'FontSize', 13);
    saveAll(fig, 'emergency_impact.png');

    %% 7. Actual vs Predicted Waiting Time
    fig = figure('Visible', 'off', 'Color', 'w', 'Position', [100 100 960 540]);
    yT = modelBundle.yTest;
    yP = modelBundle.bestPredTest;
    scatter(yT, yP, 26, [0.06 0.46 0.43], 'filled', 'MarkerFaceAlpha', 0.65);
    hold on;
    lims = [min([yT; yP]) - 3, max([yT; yP]) + 3];
    plot(lims, lims, '--', 'Color', [0.85 0.15 0.15], 'LineWidth', 1.8);
    xlim(lims); ylim(lims);
    xlabel('Actual Waiting Time (minutes)', 'FontWeight', 'bold', 'FontSize', 12);
    ylabel('Predicted Waiting Time (minutes)', 'FontWeight', 'bold', 'FontSize', 12);
    title(sprintf('Actual vs Predicted Waiting Time (%s)', modelBundle.bestModelName), ...
        'FontWeight', 'bold', 'FontSize', 14);
    legend({'Test Observations (Chronological 20%)', 'Ideal Fit (y = x)'}, 'Location', 'northwest');
    set(gca, 'FontSize', 11, 'Box', 'off', 'XGrid', 'on', 'YGrid', 'on', 'GridAlpha', 0.2);
    saveAll(fig, 'actual_vs_predicted.png');

    %% 8. Machine Learning Model Performance Comparison
    fig = figure('Visible', 'off', 'Color', 'w', 'Position', [100 100 980 540]);
    mNames = string({modelBundle.allMetrics.modelName});
    maes = [modelBundle.allMetrics.MAE];
    rmses = [modelBundle.allMetrics.RMSE];
    r2s = [modelBundle.allMetrics.R2];

    subplot(1, 2, 1);
    b8 = bar([maes; rmses]', 'grouped');
    b8(1).FaceColor = [0.06 0.46 0.43];
    b8(2).FaceColor = [0.15 0.39 0.92];
    set(gca, 'XTick', 1:numel(mNames), 'XTickLabel', mNames, 'XTickLabelRotation', 20, ...
        'FontSize', 10, 'Box', 'off', 'YGrid', 'on');
    ylabel('Error (minutes)', 'FontWeight', 'bold');
    title('Test Error Comparison (MAE vs RMSE)', 'FontWeight', 'bold');
    legend({'MAE', 'RMSE'}, 'Location', 'northeast');

    subplot(1, 2, 2);
    b8r = bar(r2s, 'FaceColor', 'flat', 'EdgeColor', 'none', 'BarWidth', 0.55);
    b8r.CData = [0.31 0.27 0.90; 0.05 0.65 0.91; 0.02 0.59 0.41; 0.92 0.35 0.05];
    set(gca, 'XTick', 1:numel(mNames), 'XTickLabel', mNames, 'XTickLabelRotation', 20, ...
        'FontSize', 10, 'Box', 'off', 'YGrid', 'on');
    ylabel('R-squared (R^2)', 'FontWeight', 'bold');
    title('Test R-squared Score Comparison', 'FontWeight', 'bold');
    for i = 1:numel(r2s)
        text(i, max(0.02, r2s(i)) + 0.02, sprintf('%.3f', r2s(i)), ...
            'HorizontalAlignment', 'center', 'FontWeight', 'bold');
    end

    sgtitle('MATLAB Machine Learning Model Performance Comparison', 'FontWeight', 'bold', 'FontSize', 14);
    saveAll(fig, 'model_performance.png');

    fprintf('[generate_visualizations] Generated all 8 MATLAB charts successfully.\n');
end

function saveChartCopies(fig, filename, outDirs)
    for d = 1:numel(outDirs)
        outPath = fullfile(outDirs{d}, filename);
        exportgraphics(fig, outPath, 'Resolution', 200);
    end
    close(fig);
end

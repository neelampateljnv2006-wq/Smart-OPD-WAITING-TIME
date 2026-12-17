function modelBundle = train_model(procTable, prepMeta, outputsDir)
% TRAIN_MODEL Chronological train/test split and multi-model ML training in MATLAB.
%   Trains and compares:
%     1. Linear Regression (fitlm)
%     2. Regression Tree (fitrtree)
%     3. Random Forest (TreeBagger)
%     4. Ensemble Regression (fitrensemble LSBoost)

    if nargin < 3 || isempty(outputsDir)
        thisDir = fileparts(mfilename('fullpath'));
        outputsDir = fullfile(thisDir, 'outputs');
    end
    if ~isfolder(outputsDir)
        mkdir(outputsDir);
    end

    rng(42); % Reproducible training

    n = height(procTable);
    splitIdx = floor(0.80 * n);
    trainTbl = procTable(1:splitIdx, :);
    testTbl = procTable(splitIdx+1:end, :);

    % Compute Average_Consultation_Duration ONLY on train split to prevent leakage
    globalAvgConsult = mean(trainTbl.consultation_duration_mins);
    docs = prepMeta.catMaps.doctor_name;
    docAvgMap = containers.Map('KeyType', 'char', 'ValueType', 'double');
    for d = 1:numel(docs)
        m = trainTbl.doctor_name == docs(d);
        if any(m)
            docAvgMap(char(docs(d))) = mean(trainTbl.consultation_duration_mins(m));
        else
            docAvgMap(char(docs(d))) = globalAvgConsult;
        end
    end

    depts = prepMeta.catMaps.department;
    deptAvgMap = containers.Map('KeyType', 'char', 'ValueType', 'double');
    for d = 1:numel(depts)
        m = trainTbl.department == depts(d);
        if any(m)
            deptAvgMap(char(depts(d))) = mean(trainTbl.consultation_duration_mins(m));
        else
            deptAvgMap(char(depts(d))) = globalAvgConsult;
        end
    end

    trainAvgConsult = zeros(height(trainTbl), 1);
    for i = 1:height(trainTbl)
        trainAvgConsult(i) = docAvgMap(char(trainTbl.doctor_name(i)));
    end
    testAvgConsult = zeros(height(testTbl), 1);
    for i = 1:height(testTbl)
        testAvgConsult(i) = docAvgMap(char(testTbl.doctor_name(i)));
    end

    trainTbl.Avg_Consult_Duration = trainAvgConsult;
    testTbl.Avg_Consult_Duration = testAvgConsult;

    fNames = prepMeta.featureNames;
    XTrain = zeros(height(trainTbl), numel(fNames));
    XTest = zeros(height(testTbl), numel(fNames));
    for c = 1:numel(fNames)
        XTrain(:, c) = double(trainTbl.(fNames{c}));
        XTest(:, c) = double(testTbl.(fNames{c}));
    end

    yTrain = double(trainTbl.Actual_Waiting_Time);
    yTest = double(testTbl.Actual_Waiting_Time);

    % 1. Linear Regression
    mdlLR = fitlm(XTrain, yTrain);
    predLR = predict(mdlLR, XTest);
    metLR = evaluate_model(yTest, predLR, 'Linear Regression');

    % 2. Regression Tree
    mdlTree = fitrtree(XTrain, yTrain, 'MinLeafSize', 12, 'MaxNumSplits', 40);
    predTree = predict(mdlTree, XTest);
    metTree = evaluate_model(yTest, predTree, 'Regression Tree');

    % 3. Random Forest (TreeBagger)
    mdlRF = TreeBagger(120, XTrain, yTrain, 'Method', 'regression', ...
        'MinLeafSize', 8, 'OOBPrediction', 'on');
    predRF = predict(mdlRF, XTest);
    if iscell(predRF)
        predRF = cellfun(@str2double, predRF);
    end
    metRF = evaluate_model(yTest, predRF, 'Random Forest (TreeBagger)');

    % 4. Ensemble Regression (LSBoost)
    t = templateTree('MaxNumSplits', 10, 'MinLeafSize', 10);
    mdlEns = fitrensemble(XTrain, yTrain, 'Method', 'LSBoost', ...
        'NumLearningCycles', 120, 'LearnRate', 0.06, 'Learners', t);
    predEns = predict(mdlEns, XTest);
    metEns = evaluate_model(yTest, predEns, 'Ensemble Regression (LSBoost)');

    allMetrics = [metLR; metTree; metRF; metEns];
    rmses = [metLR.RMSE, metTree.RMSE, metRF.RMSE, metEns.RMSE];
    [~, bestIdx] = min(rmses);

    models = {mdlLR, mdlTree, mdlRF, mdlEns};
    preds = {predLR, predTree, predRF, predEns};

    bestModel = models{bestIdx};
    bestModelName = allMetrics(bestIdx).modelName;
    bestPredTest = preds{bestIdx};

    fprintf('\n=== MATLAB Model Evaluation (Chronological 80/20 Split) ===\n');
    for i = 1:numel(allMetrics)
        fprintf('%-28s | MAE: %6.2f | MSE: %7.2f | RMSE: %6.2f | R2: %6.4f\n', ...
            allMetrics(i).modelName, allMetrics(i).MAE, allMetrics(i).MSE, ...
            allMetrics(i).RMSE, allMetrics(i).R2);
    end
    fprintf('Selected Best Model: %s\n\n', bestModelName);

    modelBundle = struct();
    modelBundle.bestModel = bestModel;
    modelBundle.bestModelName = bestModelName;
    modelBundle.allMetrics = allMetrics;
    modelBundle.featureNames = fNames;
    modelBundle.catMaps = prepMeta.catMaps;
    modelBundle.sortedDoctors = prepMeta.sortedDoctors;
    modelBundle.docAvgConsult = docAvgMap;
    modelBundle.deptAvgConsult = deptAvgMap;
    modelBundle.globalAvgConsult = globalAvgConsult;
    modelBundle.lrIntercept = mdlLR.Coefficients.Estimate(1);
    modelBundle.lrBeta = mdlLR.Coefficients.Estimate(2:end);
    modelBundle.trainSize = height(trainTbl);
    modelBundle.testSize = height(testTbl);
    modelBundle.splitDate = datestr(testTbl.VisitDateDT(1), 'yyyy-mm-dd');
    modelBundle.yTest = yTest;
    modelBundle.bestPredTest = bestPredTest;
    modelBundle.predLR = predLR;
    modelBundle.predTree = predTree;
    modelBundle.predRF = predRF;
    modelBundle.predEns = predEns;
    modelBundle.trainedAt = datestr(now, 'yyyy-mm-dd HH:MM:SS');

    matPath = fullfile(outputsDir, 'smart_opd_model.mat');
    save(matPath, '-struct', 'modelBundle');

    metricsExport = struct();
    metricsExport.bestModelName = bestModelName;
    metricsExport.trainSize = modelBundle.trainSize;
    metricsExport.testSize = modelBundle.testSize;
    metricsExport.splitDate = modelBundle.splitDate;
    metricsExport.trainedAt = modelBundle.trainedAt;
    metricsExport.models = allMetrics;

    jsonPath = fullfile(outputsDir, 'model_metrics.json');
    fid = fopen(jsonPath, 'w', 'n', 'UTF-8');
    fprintf(fid, '%s', jsonencode(metricsExport, 'PrettyPrint', true));
    fclose(fid);

    fprintf('[train_model] Saved model bundle to %s\n', matPath);
    fprintf('[train_model] Saved metrics JSON to %s\n', jsonPath);
end

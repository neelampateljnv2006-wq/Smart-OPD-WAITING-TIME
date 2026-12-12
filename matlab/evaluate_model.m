function metrics = evaluate_model(yTrue, yPred, modelName)
% EVALUATE_MODEL Compute MAE, MSE, RMSE, and R-squared for regression predictions.

    yTrue = double(yTrue(:));
    yPred = double(yPred(:));
    err = yTrue - yPred;

    mae = mean(abs(err));
    mse = mean(err .^ 2);
    rmse = sqrt(mse);
    ssRes = sum(err .^ 2);
    ssTot = sum((yTrue - mean(yTrue)) .^ 2);
    if ssTot > 0
        r2 = 1 - (ssRes / ssTot);
    else
        r2 = 0;
    end

    metrics = struct();
    metrics.modelName = string(modelName);
    metrics.MAE = round(mae, 4);
    metrics.MSE = round(mse, 4);
    metrics.RMSE = round(rmse, 4);
    metrics.R2 = round(r2, 4);
end

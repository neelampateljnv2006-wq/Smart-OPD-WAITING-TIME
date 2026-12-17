function smart_opd_live_worker(serverUrl, pollSeconds)
%SMART_OPD_LIVE_WORKER  Desktop MATLAB app that answers Smart OPD waiting-time predictions live.
%
%   smart_opd_live_worker                          % website on this computer, ask every 2 seconds
%   smart_opd_live_worker('http://127.0.0.1:5000', 2)
%
%   How it works
%     The website saves each prediction request in its SQLite database. This app asks the website
%     every few seconds "is anything pending?", runs predict_waiting_time.m (your trained model in
%     matlab/outputs/smart_opd_model.mat) and sends the answer back. The website then shows it to the user.
%
%   Needs: desktop MATLAB on the SAME computer (or network) as the website, and a trained model
%   (run run_all_pipeline.m once). It is NOT possible from MATLAB Online.
%
%   The secret worker key is read automatically from ../instance/matlab_worker_key.txt, or from the
%   environment variable SMART_OPD_MATLAB_KEY (setenv('SMART_OPD_MATLAB_KEY','...')).

    if nargin < 1 || isempty(serverUrl),  serverUrl = 'http://127.0.0.1:5000'; end
    if nargin < 2 || isempty(pollSeconds), pollSeconds = 2; end
    serverUrl = regexprep(char(serverUrl), '/+$', '');

    thisDir = fileparts(mfilename('fullpath'));
    addpath(thisDir);
    workerKey = readWorkerKey(thisDir);
    hostName  = getenv('COMPUTERNAME');
    if isempty(hostName), hostName = getenv('HOSTNAME'); end
    if isempty(hostName), hostName = 'unknown'; end
    release = version('-release');

    readOpts  = weboptions('HeaderFields', {'X-Worker-Key', workerKey}, 'Timeout', 10, 'ContentType', 'json');
    writeOpts = weboptions('HeaderFields', {'X-Worker-Key', workerKey}, 'Timeout', 10, ...
                           'MediaType', 'application/json', 'ContentType', 'json');

    answered = 0;
    failed   = 0;

    % ---- small window ------------------------------------------------------------------------
    fig = uifigure('Name', 'Smart OPD - MATLAB Live Worker', 'Position', [100 100 560 380], ...
                   'CloseRequestFcn', @(~, ~) onClose());
    grid = uigridlayout(fig, [4 3]);
    grid.RowHeight = {28, 28, '1x', 34};
    grid.ColumnWidth = {28, '1x', 110};
    lamp = uilamp(grid, 'Color', [0.6 0.6 0.6]);
    lamp.Layout.Row = 1; lamp.Layout.Column = 1;
    statusLabel = uilabel(grid, 'Text', 'Starting...', 'FontWeight', 'bold');
    statusLabel.Layout.Row = 1; statusLabel.Layout.Column = [2 3];
    countLabel = uilabel(grid, 'Text', 'Answered: 0   Failed: 0');
    countLabel.Layout.Row = 2; countLabel.Layout.Column = [1 2];
    toggleBtn = uibutton(grid, 'Text', 'Stop', 'ButtonPushedFcn', @(~, ~) onToggle());
    toggleBtn.Layout.Row = 2; toggleBtn.Layout.Column = 3;
    logArea = uitextarea(grid, 'Editable', 'off', 'Value', {''});
    logArea.Layout.Row = 3; logArea.Layout.Column = [1 3];
    hint = uilabel(grid, 'Text', ['Website: ' serverUrl '   |   Keep this window open while patients use the site.'], 'FontSize', 11);
    hint.Layout.Row = 4; hint.Layout.Column = [1 3];

    tmr = timer('ExecutionMode', 'fixedSpacing', 'Period', pollSeconds, 'BusyMode', 'drop', ...
                'Name', 'SmartOPDLiveWorker', 'TimerFcn', @(~, ~) pollOnce());
    start(tmr);
    logLine('Worker started.');

    % ---- nested helpers (share the variables above) ------------------------------------------
    function pollOnce()
        if ~isvalid(fig), return; end
        try
            url = sprintf('%s/api/live-matlab/next?limit=5&host=%s&ver=%s', serverUrl, ...
                          urlencode(hostName), urlencode(release));
            data = webread(url, readOpts);
            setStatus([0 0.65 0.2], 'Connected - waiting for predictions');
            reqs = data.requests;
            if isempty(reqs), return; end
            if isstruct(reqs), reqs = num2cell(reqs); end
            for k = 1:numel(reqs)
                answerRequest(reqs{k});
            end
        catch err
            setStatus([0.85 0.1 0.1], ['Cannot reach website: ' err.message]);
        end
    end

    function answerRequest(req)
        p = req.payload;
        tmp = [tempname '.json'];
        try
            evalc(['predict_waiting_time(p.department, p.doctor_id, p.appointment_time, ' ...
                   'p.arrival_time, p.patients_ahead, p.doctor_status, p.doctor_availability, ' ...
                   'p.emergency_cases, p.expected_consult_mins, tmp);']);
            res = jsondecode(fileread(tmp));
            webwrite([serverUrl '/api/live-matlab/result'], ...
                     struct('id', req.id, 'ok', true, 'result', res, 'error', ''), writeOpts);
            answered = answered + 1;
            logLine(sprintf('#%d  %s  ->  %.1f min (%s)', req.id, char(p.department), res.predicted_wait_mins, res.wait_category));
        catch err
            failed = failed + 1;
            logLine(sprintf('#%d  FAILED: %s', req.id, err.message));
            try
                webwrite([serverUrl '/api/live-matlab/result'], ...
                         struct('id', req.id, 'ok', false, 'result', struct(), 'error', err.message), writeOpts);
            catch
            end
        end
        if isfile(tmp), delete(tmp); end
        countLabel.Text = sprintf('Answered: %d   Failed: %d', answered, failed);
    end

    function onToggle()
        if strcmp(tmr.Running, 'on')
            stop(tmr); toggleBtn.Text = 'Start'; setStatus([0.6 0.6 0.6], 'Paused'); logLine('Paused.');
        else
            start(tmr); toggleBtn.Text = 'Stop'; logLine('Resumed.');
        end
    end

    function onClose()
        try, stop(tmr); delete(tmr); catch, end
        delete(fig);
    end

    function setStatus(color, text)
        if ~isvalid(fig), return; end
        lamp.Color = color;
        statusLabel.Text = text;
    end

    function logLine(text)
        if ~isvalid(fig), return; end
        lines = [{[datestr(now, 'HH:MM:SS') '  ' text]}; logArea.Value(:)];
        logArea.Value = lines(1:min(numel(lines), 200));
    end
end

function key = readWorkerKey(thisDir)
    key = strtrim(getenv('SMART_OPD_MATLAB_KEY'));
    if ~isempty(key), return; end
    keyFile = fullfile(thisDir, '..', 'instance', 'matlab_worker_key.txt');
    if isfile(keyFile)
        key = strtrim(fileread(keyFile));
    end
    if isempty(key)
        error('SmartOPD:NoWorkerKey', ['Worker key not found. Start the website once (python app.py) so that ' ...
              'instance/matlab_worker_key.txt is created, or run setenv(''SMART_OPD_MATLAB_KEY'', ''<key>'').']);
    end
end

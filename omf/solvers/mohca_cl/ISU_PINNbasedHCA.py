# -*- coding: utf-8 -*-
"""
Run Iowa State PINN-based photovoltaic hosting-capacity analysis routines for MOHCA
workflows.
"""
import numpy as np
import pandas as pd
import os
import random
import warnings
from numbers import Integral
from pathlib import Path

_STEP_KW = 0.5
_BATCH_SIZE = 200
# Count model calls. A year of hourly data costs
# 44 forward batches per trial, even for a single injection location.
_BATCHES_PER_BUS = 100_000


def _trial_budget(timestamps, buses, selected, max_steps=None):
    """Reserve equal search work per bus. A subset can request unused shares."""
    batches = (timestamps + _BATCH_SIZE - 1) // _BATCH_SIZE
    if max_steps is None:
        steps = _BATCHES_PER_BUS // batches
        if not steps:
            raise ValueError("Iowa State meter panel exceeds the search budget for one trial.")
        return steps

    # An explicit count must fit the same total work as an all-bus run.
    limit = _BATCHES_PER_BUS * buses // (batches * selected)
    if max_steps > limit:
        raise ValueError(f"max_steps exceeds the search budget of {limit} trials per selected bus.")
    return int(max_steps)


def _checked_squared_voltages(predicted_squared_voltages):
    squared = np.asarray(predicted_squared_voltages).ravel()
    if not squared.size or not np.isfinite(squared).all() or (squared < 0).any():
        raise ValueError("Iowa State PINN produced an invalid squared voltage; cannot determine hosting capacity.")
    return squared


def _max_voltage_deviation(predicted_squared_voltages):
    return np.sqrt(_checked_squared_voltages(predicted_squared_voltages).max()) - 1


def _last_safe_kw(predict_squared_voltages, *, max_steps=_BATCHES_PER_BUS):
    """Scan 0.5 kW steps until any bus at any timestamp reaches 1.05 pu.

    A violating baseline leaves no verified point. The iteration guard also
    yields an unknown limit if the model never predicts a crossing.
    """
    last_safe = np.nan
    for step in range(max_steps + 1):
        kw = step * _STEP_KW
        squared = _checked_squared_voltages(predict_squared_voltages(kw))
        # Test in the prediction's units. Taking a root and subtracting 1
        # can round an exact threshold down to a passing deviation.
        if (squared >= 1.05 ** 2).any():
            return last_safe
        last_safe = kw
    warnings.warn(
        f"Iowa State found no voltage crossing through {last_safe:.10g} kW. "
        "Capacity is unknown. The search budget was exhausted.",
        RuntimeWarning, stacklevel=2,
    )
    return np.nan


def _meter_panel(input_csv_path):
    """Align all three measurements on the same exact bus IDs and UTC timestamps."""
    values = ['kw_reading', 'kvar_reading', 'v_reading']
    data = pd.read_csv(input_csv_path, usecols=['busname', 'datetime', *values],
                       converters={'busname': str, 'datetime': str})
    if data.empty or data['busname'].str.strip().eq('').any():
        raise ValueError("Iowa State requires a nonempty busname for each reading.")
    data['datetime'] = pd.to_datetime(data['datetime'], utc=True, errors='coerce')
    if data['datetime'].isna().any():
        raise ValueError("Missing or invalid meter timestamp.")
    if data.duplicated(['busname', 'datetime']).any():
        raise ValueError("Duplicate meter reading for the same bus and timestamp.")

    input_buses = data['busname'].unique().tolist()
    if len(data) != len(input_buses) * data['datetime'].nunique():
        raise ValueError("Incomplete meter data. Every bus must have the same timestamps.")
    # A fixed column order makes seeded training independent of CSV order. Sorting
    # by length then literal text preserves bus1 ... bus50 in the published fixture.
    buses = sorted(input_buses, key=lambda name: (len(name), name))
    panel = data.pivot(index='datetime', columns='busname', values=values).sort_index()
    p, q, v = (panel[key][buses].to_numpy(dtype=float) for key in values)
    if not all(np.isfinite(matrix).all() for matrix in (p, q, v)):
        raise ValueError("Every bus and timestamp requires finite kW, kvar and voltage.")
    return input_buses, buses, np.hstack((p, q)), v


def _selected_columns(nodes_selected, input_buses, buses):
    """Translate caller positions or literal bus names to the model's column order."""
    if isinstance(nodes_selected, Integral) and not isinstance(nodes_selected, bool) and nodes_selected == 0:
        return range(len(buses))
    if not isinstance(nodes_selected, (list, tuple, range)) or not nodes_selected:
        raise ValueError("Select 0 for all buses or provide a nonempty list of bus positions or names.")
    by_name = {name: i for i, name in enumerate(buses)}
    selected = []
    for selector in nodes_selected:
        if isinstance(selector, Integral) and not isinstance(selector, bool) and 0 <= selector < len(input_buses):
            selector = input_buses[selector]
        if not isinstance(selector, str) or selector not in by_name:
            raise ValueError(f"Unknown Iowa State bus selector: {selector!r}")
        selected.append(by_name[selector])
    if len(set(selected)) != len(selected):
        raise ValueError("Duplicate Iowa State bus selection.")
    return selected


def PINN_HC(input_csv_path, output_csv_path, nodes_selected=0, *, max_steps=None):
    """Run Iowa State hosting capacity with string or Path input and output paths.

    The default 0 selects all buses. A list selects zero-based positions in
    first-appearance order in the input CSV, or exact bus names (including
    numeric-looking strings). Results follow the requested selection order.
    max_steps counts positive 0.5 kW trials per selected bus, excluding
    baseline. By default each bus gets 100,000 batches of 200 timestamps.
    Explicit counts must fit the entire panel's batch budget, even when
    requesting a subset. kW_hostable is the last step below the
    first crossing. A failing baseline or exhausted search yields NaN
    in the dataframe and a blank cell in the CSV.
    Return the results dataframe and the return value of writing the CSV.
    """
    # Beyond 2**24 steps the float32 input cannot distinguish consecutive
    # 0.5 kW injections even at zero load.
    if max_steps is not None and (
        isinstance(max_steps, bool) or not isinstance(max_steps, Integral) or not 1 <= max_steps <= 2**24
    ):
        raise ValueError("max_steps must be an integer from 1 to 16777216, or None for automatic.")
    input_buses, buses, PQ_data, V = _meter_panel(input_csv_path)
    selectednodes = _selected_columns(nodes_selected, input_buses, buses)
    node_number = len(buses)
    max_steps = _trial_budget(len(PQ_data), node_number, len(selectednodes), max_steps)
    output_csv_path = Path(output_csv_path)

    import torch
    import torch.nn as nn
    import torch.utils.data as Data
    from torch.autograd import Variable

    def set_device():
        device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
        # print('Using device:', device)    
        return device

    def set_seed(seed: int = 42) -> None:
        np.random.seed(seed)
        random.seed(seed)
        torch.manual_seed(seed)
        torch.cuda.manual_seed(seed)
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False
        os.environ["PYTHONHASHSEED"] = str(seed)
        # print(f"Random seed set as {seed}")
        
    device = set_device()
    set_seed()

    def TrainTestSplit(x_data, y_data, perc, node_number):  
        device = set_device()

        splitpoint = round(x_data.shape[0]*perc)
        x_data_train = torch.tensor(x_data[:splitpoint :], dtype=torch.float32).to(device)
        y_data_train = torch.tensor(y_data[:splitpoint :], dtype=torch.float32).to(device)
        x_data_test = torch.tensor(x_data[splitpoint: :], dtype=torch.float32).to(device)
        y_data_test = torch.tensor(y_data[splitpoint: :], dtype=torch.float32).to(device) 
        
        x_data_train_P_xf = (x_data_train[:,:node_number] - x_data_train[:,:node_number].mean())/ x_data_train[:,:node_number].std()
        x_data_train_Q_xf = (x_data_train[:,node_number:] - x_data_train[:,node_number:].mean())/ x_data_train[:,node_number:].std()
        
        y_data_train_xf = (y_data_train - y_data_train.mean())/ y_data_train.std()  
        x_data_train_xf = torch.concat((x_data_train_P_xf, x_data_train_Q_xf), axis=1)

        
        x_data_test_P_xf = (x_data_test[:,:node_number] - x_data_train[:,:node_number].mean())/ x_data_train[:,:node_number].std()
        x_data_test_Q_xf = (x_data_test[:,node_number:] - x_data_train[:,node_number:].mean())/ x_data_train[:,node_number:].std()
        
        x_data_test_xf = torch.concat((x_data_test_P_xf, x_data_test_Q_xf), axis=1)

        x_reverse_P_xf_mean = torch.ones(node_number, dtype=torch.float32).to(device)
        x_reverse_P_xf_std = torch.ones(node_number, dtype=torch.float32).to(device)
        x_reverse_P_xf_mean = x_reverse_P_xf_mean*x_data_train[:,:node_number].mean()
        x_reverse_P_xf_std = x_reverse_P_xf_std*x_data_train[:,:node_number].std() 

        x_reverse_Q_xf_mean = torch.ones(node_number, dtype=torch.float32).to(device)
        x_reverse_Q_xf_std = torch.ones(node_number, dtype=torch.float32).to(device)
        x_reverse_Q_xf_mean = x_reverse_Q_xf_mean*x_data_train[:,node_number:].mean()
        x_reverse_Q_xf_std = x_reverse_Q_xf_std*x_data_train[:,node_number:].std() 
        

        x_reverse_xf_mean = torch.concat((x_reverse_P_xf_mean, x_reverse_Q_xf_mean))
        x_reverse_xf_std = torch.concat((x_reverse_P_xf_std, x_reverse_Q_xf_std))

        
        y_reverse_xf_mean = torch.ones(node_number, dtype=torch.float32).to(device)
        y_reverse_xf_std = torch.ones(node_number, dtype=torch.float32).to(device)
        

        y_reverse_xf_mean = y_reverse_xf_mean*y_data_train[:,:node_number].mean()
        y_reverse_xf_std = y_reverse_xf_std*y_data_train[:,:node_number].std() 
        
        return x_data_train_xf, \
            y_data_train_xf, \
            x_data_test_xf, \
            y_data_test, \
            y_reverse_xf_mean,\
            y_reverse_xf_std,\
            x_reverse_xf_mean,\
            x_reverse_xf_std 
            

    
    def model_selection(model_name, node_number):
        '''
        Parameters
        ----------
        model_name : char
            Select specific model for the voltage calculation
        node_number : int
            Enter the nodenumber as the customer number
        Returns
        -------
        Return initialized model

        '''
            
        class Linearlize_totalpower_OLTC_Net(nn.Module):
            
            def __init__(self, node_number):
                """
                Internal helper for isu pinnbased hca init processing.
                """
                super(Linearlize_totalpower_OLTC_Net, self).__init__()   
                
                self.node_number = node_number
                self.A = nn.Linear(node_number, node_number, bias=False)
                self.A.weight = torch.nn.Parameter(torch.from_numpy(np.identity(node_number)))# initialize the weight of B layer      
                self.B = nn.Linear(node_number, node_number, bias=False)  
                self.B.weight = torch.nn.Parameter(torch.from_numpy(np.identity(node_number)))# initialize the weight for test    
                self.K =  Variable(torch.randn(1, node_number).type(dtype=torch.float32), requires_grad=True).to(device)   
                
                self.Layer1 = nn.Linear(3*node_number, 2*node_number, bias=True)
                self.Layer1.weight = torch.nn.Parameter(torch.from_numpy(np.zeros( (2*node_number, node_number*3) ))) 
                self.Layer2 = nn.Linear(2*node_number, node_number, bias=True)
                self.Layer2.weight = torch.nn.Parameter(torch.from_numpy(np.zeros( (node_number, node_number*2))))
                
                self.AF1 = nn.Sigmoid()
                self.AF2 = nn.LeakyReLU(0.2)
                self.AF3 = nn.ReLU()
                self.AF4 = nn.Tanh()
                
                
                self.Total_load_adjust1 = nn.Linear(2*node_number + 2, 2*node_number, bias=True)
                self.Total_load_adjust2 = nn.Linear(2*node_number, node_number, bias=True)
                self.Total_load_adjust1.weight = torch.nn.Parameter(torch.from_numpy(np.zeros( (2*node_number , 2*node_number +2))))
                self.Total_load_adjust2.weight = torch.nn.Parameter(torch.from_numpy(np.zeros( (node_number, 2*node_number))))
        
        
                self.Combine = nn.Linear(node_number, node_number, bias=True)
                self.Combine.weight = torch.nn.Parameter(torch.from_numpy( np.identity(node_number)  ) )# initialize the weight for test 
                # self.Combine.bias = torch.nn.Parameter(torch.from_numpy(  np.random.rand(node_number).reshape((node_number,1))   ) )# initialize the weight for test 
                
                self.dropout = nn.Dropout(0.25)
                
                for name, p in self.Combine.named_parameters():
                    if name=='weight':
                        p.requires_grad=False  
        
            def forward(self, x): 
                """
                Implement forward behavior for Linearlize_totalpower_OLTC_Net instances.
                """
                xp = self.A(x[:,:self.node_number])
                xq = self.B(x[:,self.node_number:])
                
                xpq = xp + xq
        
                v = self.Combine(xpq)
                
                x_2 = torch.pow(x, 2)
                xpqv = torch.concat((x_2, v), dim=1)
                xpqv = self.Layer1(xpqv)
                xpqv = self.AF4(xpqv)
                xpqv = self.Layer2(xpqv)
                xpqv = self.AF4(xpqv)
                
                v_final = xpqv + v
                xp_sum = torch.reshape(torch.sum(xp, axis = 1), (-1,1))
                xq_sum = torch.reshape(torch.sum(xq, axis = 1), (-1,1))
                  
                total_pqv = torch.concat((xp_sum, xq_sum, xp, xq), dim=1)
                total_pqv = self.Total_load_adjust1(total_pqv)
                total_pqv = self.AF4(total_pqv)
                total_pqv = self.Total_load_adjust2(total_pqv)
                total_pqv = self.AF4(total_pqv)
                
                total_pqv_final = v_final + total_pqv
                
                
                return total_pqv_final, xpqv, total_pqv,v


        model = Linearlize_totalpower_OLTC_Net(node_number).float().to(device)

        return model
    
    # ********************************************************************************
    #                     Data loading and formating
    # ********************************************************************************
    batch_size = _BATCH_SIZE
    v_base = 120
    V = V / v_base # convert to Per Unit Value
    V = np.power(V, 2)
    V_data = V
    
    x_data_train_xf, y_data_train_xf, x_data_test_xf, y_data_test, y_reverse_xf_mean, y_reverse_xf_std, x_reverse_xf_mean,x_reverse_xf_std = TrainTestSplit(PQ_data, V_data, 1, node_number)
    torch_dataset = Data.TensorDataset(x_data_train_xf, y_data_train_xf)
    
    loader_train = Data.DataLoader( 
        dataset=torch_dataset,  # torch TensorDataset format
        batch_size=batch_size,  # mini batch size
        shuffle=False,  #
        )
    
    
    # torch_dataset_test = Data.TensorDataset(x_data_test_xf, y_data_test)
    
    
    # loader_test = Data.DataLoader(
    #     dataset=torch_dataset_test,  # torch TensorDataset format
    #     batch_size=batch_size,  # mini batch size
    #     shuffle=False,  
    #     )
    
    # ********************************************************************************
    #                     Model Building an Training
    # ********************************************************************************
    
    model = model_selection('Linearlize_totalpower_Net', node_number)
      
    actual_test_results = []
    predict_test_results = []
    # actual_train_results = []
    # predict_train_results = []
    loss_func = nn.MSELoss()
    epoch_parameter = 3000
    Beta = 0.0005
    regularization_type = 'L'
    #------------Adaptive Learning Rate---------------
    optimizer = torch.optim.SGD(model.parameters(), lr=0.5, momentum=0.01)
    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lr_lambda=lambda epoch:0.95**(epoch//200))
    Epoch_loss_record = []

    
    
    for i in range(epoch_parameter):
        running_loss = 0.0
        running_regular = 0.0
        loss_view = 0.0    
        # print("| Learning Rate in Epoch {0} ： {1:4.2f}|".format(i, optimizer.param_groups[0]['lr']))
        
        for step, (batch_x, batch_y) in enumerate(loader_train):
            
            out, linearlize_error_comp, uplevel_voltage_influence, v= model(batch_x)
            
       
            if regularization_type == 'L':
                # A weight 
                A_weight = torch.norm(model.A.weight, 2)
                A_w = torch.norm(model.A.weight, 1)
                # B weight
                B_weight = torch.norm(model.B.weight, 2)
                B_w = torch.norm(model.B.weight, 1)
                # linearlize_error_comp
                error_comp = torch.norm(linearlize_error_comp, 2)
                # uplevel_voltage_influence
                voltage_influence = torch.norm(uplevel_voltage_influence, 2)
                # keep A and B positive
                
                keep_positive = torch.abs(-model.A.weight.sum() - torch.norm(model.A.weight, 1)) + torch.abs(-model.B.weight.sum() - torch.norm(model.B.weight, 1))
                
                regularization_loss = Beta*( A_weight + 0.00*A_w + B_weight + 0.00*B_w + 0.1*error_comp + 0*voltage_influence + 0.1*keep_positive)
           
                regularization_loss = regularization_loss.cpu()
                
            elif regularization_type == 'No':
                 
                 regularization_loss = 0
                
    
            loss = loss_func(out,batch_y) + regularization_loss + 0.5*loss_func(v,batch_y)
            optimizer.zero_grad()                     
            loss.backward()  
    
            
            temp_A = (model.A.weight.grad.clone() + model.A.weight.grad.clone().T)/2
            model.A.weight.grad = nn.Parameter(temp_A)
            temp_B = (model.B.weight.grad.clone() + model.B.weight.grad.clone().T)/2
            model.B.weight.grad = nn.Parameter(temp_B)
            
            optimizer.step()
            running_loss += loss.item()
            running_regular = running_regular + regularization_loss
            loss_view += loss.item()
    
        scheduler.step()
        
                
        # print('| Epoch:{} | Sum_Loss:{:.5f} | Reg:{:5.2f} | Loss:{:5.2f} |'.format(i+1, loss_view, running_regular, loss_view-running_regular))
        Epoch_loss_record.append(loss_view)
    
    # Modified
    modelDir = output_csv_path.parent
    filepath =  Path(modelDir, 'Pysical_Model.pt')
    torch.save(model.state_dict(), filepath)  
    
    
    # ********************************************************************************
    #                     Locational Hosting Capacity Analysis
    # ********************************************************************************
    def predict_squared_voltages(node, added_kw):
        # Inject at one bus with kvar unchanged. Check the same kW at every
        # timestamp so a step is accepted only if the whole panel passes.
        trial = PQ_data.copy()
        trial[:, node] -= added_kw
        x = torch.tensor(trial, dtype=torch.float32, device=device)
        x = (x - x_reverse_xf_mean) / x_reverse_xf_std
        predictions = torch.cat([model(batch)[0] for batch in x.split(batch_size)])
        squared = predictions * y_reverse_xf_std + y_reverse_xf_mean
        return squared.cpu().numpy()

    results = []
    with torch.no_grad():
        for node in selectednodes:
            limit = _last_safe_kw(lambda kw: predict_squared_voltages(node, kw), max_steps=max_steps)
            results.append((buses[node], limit))

    frame = pd.DataFrame(results, columns=['busname', 'kW_hostable'])
    return frame, frame.to_csv(output_csv_path, index=False)


def sanity_check():
    """
    Perform sanity check processing for the wrapped solver workflow.
    """
    pass
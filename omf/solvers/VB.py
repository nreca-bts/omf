"""
Implement PNNL virtual-battery device and aggregation models used for demand-response
dispatch studies.
"""

import pandas as pd
import pulp
import numpy as np
from numpy import *
import math
import calendar


def month_boundaries(year):
    """Day offsets for REopt's 8,760 hours. Leap years omit December 31."""
    days = [calendar.monthrange(year, m)[1] for m in range(1, 12)]
    return [0, *np.cumsum(days).tolist(), 365]


class VirtualBattery(object):
    """ Base class for abstraction. """
    def __init__(self, ambient_temp, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number):
        # C :thermal capacitance
        # R : thermal resistance
        # P: rated power (kW) of each TCL
        # eta: COP
        # delta: temperature deadband
        # theta_s: temperature setpoint
        # N: number of TCL
        # ambient: ambient temperature
        """
        Internal helper for vb init processing.
        """
        self.ambient = ambient_temp
        self.C = capacitance
        self.R = resistance
        self.P = rated_power
        self.eta = COP
        self.delta = deadband
        self.theta_s = setpoint
        self.N = tcl_number

    def generate(self, participation_number, P0_number):

        """ Main calculation happens here. """
        #heuristic function of participation
        atan = np.arctan
        participation = participation_number
        P0 = P0_number

        P0 = np.clip(P0, 0, self.P)  # A participating device cannot shed more than its rating.
        p_lower = self.N*participation*P0 # aggregated baseline power consumption considering participation

        p_upper = self.N*participation*(self.P - P0)
        p_upper[p_upper < 0] = 0.0 # set negative power upper bound to 0
        e_ul = self.N*participation*self.C*self.delta/2/self.eta
        return p_lower, p_upper, e_ul

class AC(VirtualBattery):
    """ Derived Class for specifically AC Virtual Battery. """
    def __init__(self, theta_a, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number):
        """
        Internal helper for vb init processing.
        """
        super(AC, self).__init__(theta_a, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number)

    # self.tcl_idx = tcl_idx
        self.theta_a = self.ambient  # theta_a == ambient temperature

    def generate(self):
        #heuristic function of participation
        """
        Implement generate behavior for AC instances.
        """
        atan = np.arctan
        # participation for AC
        Ta = np.linspace(20, 45, num=51)
        participation = (atan(self.theta_a-27) - atan(Ta[0]-27))/((atan(Ta[-1]-27) - atan(Ta[0]-27)))

        participation = np.clip(participation, 0, 1)

        #P0 for AC
        P0 = (self.theta_a - self.theta_s)/self.R/self.eta # average baseline power consumption for the given temperature setpoint

        return super(AC, self).generate(participation, P0)

class HP(VirtualBattery):
    """ Derived Class for specifically HP Virtual Battery. """
    def __init__(self, theta_a, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number):
        """
        Internal helper for vb init processing.
        """
        super(HP, self).__init__(theta_a, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number)

    #  self.tcl_idx = tcl_idx
        self.theta_a = self.ambient  # theta_a == ambient temperature

    def generate(self):
        #heuristic function of participation
        """
        Implement generate behavior for HP instances.
        """
        atan = np.arctan
        # participation for HP
        Ta = np.linspace(0, 25, num=51)
        participation = 1-(atan(self.theta_a-10) - atan(Ta[0]-10))/((atan(Ta[-1]-10) - atan(Ta[0]-10)))

        participation = np.clip(participation, 0, 1)

        #P0 for HP
        P0 = (self.theta_s - self.theta_a)/self.R/self.eta

        return super(HP, self).generate(participation, P0)

class RG(VirtualBattery):
    """ Derived Class for specifically RG Virtual Battery. """
    def __init__(self, theta_a, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number):
        """
        Internal helper for vb init processing.
        """
        super(RG, self).__init__(theta_a, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number)
    # self.tcl_idx = tcl_idx
        self.theta_a = self.ambient  # theta_a == ambient temperature
    def generate(self):
        #heuristic function of participation
        """
        Implement generate behavior for RG instances.
        """
        atan = np.arctan
        # participation for RG
        participation = np.ones(self.theta_a.shape)

        participation = np.clip(participation, 0, 1)

        #P0 for RG
        P0 = (self.theta_a - self.theta_s)/self.R/self.eta # average baseline power consumption for the given temperature setpoint

        return super(RG, self).generate(participation, P0)

class WH(VirtualBattery):
    """ Derived class for specifically Water Heater Virtual Battery. """
    N_wh = 50

    def __init__(self, theta_a, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number,Tout, water, random_numbers=None, year=2001):
        """
        Internal helper for vb init processing.
        """
        super(WH, self).__init__(theta_a, capacitance, resistance, rated_power, COP, deadband, setpoint, tcl_number)

        self.C_wh = self.C*np.ones((self.N_wh, 1))  # thermal capacitance, set in parent class
        self.R_wh = self.R*np.ones((self.N_wh, 1))  # thermal resistance
        self.P_wh = self.P*np.ones((self.N_wh, 1))   # rated power (kW) of each TCL
        self.delta_wh = self.delta*np.ones((self.N_wh, 1)) # temperature deadband
        self.theta_s_wh = self.theta_s*np.ones((self.N_wh, 1)) # temperature setpoint
        self.Tout=Tout
        self.year = year
        self.water = water
        self.random_numbers = random_numbers ## for determining the water draw rate
        if random_numbers is not None:
            # Validate before NumPy truncates fractions or wraps negative profile indices.
            draws = np.asarray(random_numbers, dtype=float)
            if draws.shape != (self.N_wh, 3) or not np.isfinite(draws).all():
                raise ValueError(f"Water heater random numbers need {self.N_wh} rows of three finite values.")
            profiles, shifts, noise = draws.T
            last = water.shape[1] - 1
            if not ((profiles == np.floor(profiles)) & (profiles >= 0) & (profiles <= last)).all():
                raise ValueError(f"Water heater profile numbers must be integers between 0 and {last}.")
            if not ((shifts == np.floor(shifts)) & (shifts >= -14) & (shifts <= 0)).all():
                raise ValueError("Water heater shifts must be integers between -14 and 0.")
            if not ((noise >= 0) & (noise <= 1)).all():
                raise ValueError("Water heater noise factors must be between 0 and 1.")
        # self.N = self.para[6] # number of TCL

    def calculate_twat(self,tout_avg,tout_madif):
        """
        Calculate twat for this analysis.
        """
        tout_avg=tout_avg/5*9+32

        tout_madif=tout_madif/5*9

        ratio = 0.4 + 0.01 * (tout_avg - 44)

        lag = 35 - 1.0 * (tout_avg - 44)

        day = np.arange(365)
        daily = (tout_avg + 6) + ratio * (tout_madif / 2) * np.sin(
            np.deg2rad(0.986 * (day - 15 - lag) - 90))
        return np.repeat((daily - 32) / 1.8, 24 * 60).reshape(-1, 1)

    def prepare_pare_for_calculate_twat(self, tou_raw):
        """Annual mean and range of monthly mean temperatures for the 365 modeled days."""
        temp = np.asarray(tou_raw, dtype=float).reshape(-1)
        if temp.size not in (8760, 8760 * 60) or not np.isfinite(temp).all():
            raise ValueError("Water heaters require a year of finite hourly or minute temperatures.")
        # The dispatch model expands each hourly observation to 60 minute readings.
        daily = temp.reshape(365, -1).mean(axis=1)
        month_ends = month_boundaries(self.year)[1:-1]
        monthly = [month.mean() for month in np.split(daily, month_ends)]
        return float(daily.mean()), float(np.ptp(monthly))

    def _hourly_energy(self, theta):
        """Available equivalent electrical energy at the end of each hour."""
        at_end = theta[:, 59::60]
        available = np.abs(at_end - self.theta_s_wh) <= self.delta_wh / 2 + 0.5
        kwh = self.C_wh * self.delta_wh / (2 * self.eta)
        return (available * kwh).sum(axis=0) * self.N / self.N_wh

    def generate(self):
        # theta_a is the ambient temperature
        # theta_a = (72-32)*5.0/9*np.ones((365, 24*60))   # This is a hard-coded 72degF, converted to degCel
        """
        Implement generate behavior for WH instances.
        """
        theta_a = self.ambient#*np.ones((365, 24*60))  # theta_a == ambient temperature
        #nRow, nCol = theta_a.shape
        nRow, nCol = 365, 24*60
        theta_a = np.reshape(theta_a, [nRow*nCol, 1])
                        
        Tout1min= np.zeros((size(theta_a)));
        for i in range(len(self.Tout)):
            theta_a[i]= (self.Tout[i]+self.ambient[i])/2; # CHANGED THIS

        # h is the model time discretization step in seconds
        h = 60
        #T is the number of time step considered, i.e., T = 365*24*60 means a year
        # with 1 minute time discretization
        T = len(theta_a)
        tou_avg,maxdiff=self.prepare_pare_for_calculate_twat(self.Tout)
        twat=self.calculate_twat(tou_avg,maxdiff)
        # print twat
        
        # theta_lower is the temperature lower bound
        theta_lower_wh = self.theta_s_wh - self.delta_wh/2.0
        # theta_upper is the temperature upper bound
        theta_upper_wh = self.theta_s_wh + self.delta_wh/2.0

        # m_water is the water draw in unit of gallon per minute
        m_water = self.water#np.genfromtxt("Flow_raw_1minute_BPA.csv", delimiter=',')[1:, 1:]
        where_are_NaNs = isnan(m_water)
        m_water[where_are_NaNs] = 0	
        m_water = m_water *0.00378541178*1000/h
        m_water_row, m_water_col = m_water.shape    

        ## Calculate the water draw rate using "Flow_raw_1minute_BPA.csv" file and the use of random numbers
        water_draw = np.zeros((m_water_row, int(self.N_wh)))    
        if self.random_numbers is None: ## If no user-provided random numbers .csv file, model-generate them
            ## Create an array of 3 columns for all the random numbers needed for the water draw matrix
            ## NOTE: The three types of random numbers below are remnants from how the previous vbatDispatch code was written
            col_random_number_1 = np.random.randint(m_water_col, size=self.N_wh)
            col_random_number_2 = np.random.randint(-14, 1, size=self.N_wh)
            col_random_number_3 = np.random.random(size=self.N_wh)
            wh_random_numbers = np.column_stack((col_random_number_1, col_random_number_2, col_random_number_3))
        else: ## Use the user-provided random numbers file
            wh_random_numbers = np.array(self.random_numbers)

        ## Generate the water draw matrix using the random numbers that were either generated or user-provided
        random_numbers_1 = wh_random_numbers[:, 0].astype(int)
        random_numbers_2 = wh_random_numbers[:, 1].astype(int)
        random_numbers_3 = wh_random_numbers[:, 2].astype(float)
        for i in range(int(self.N_wh)):
            profile = np.roll(m_water[:, random_numbers_1[i]], 1 + random_numbers_2[i])
            water_draw[:, i] = profile * (1 + 0.1 * (random_numbers_3[i] - 0.5))

        first = -(
            np.matmul(theta_a, np.ones((1, self.N_wh)))
            - np.matmul(np.ones((T, 1)), self.theta_s_wh.transpose())
        )
    #    print(np.argwhere(np.isnan(first)))
        second = np.matmul(np.ones((T, 1)), self.R_wh.transpose())
    #    print(np.argwhere(np.isnan(second)))
        Po = (
            first
            / second
            - 4.2
            * np.multiply(water_draw, (55-32) * 5/9.0 - np.matmul(np.ones((T, 1)), self.theta_s_wh.transpose()))
        )
    #    print(water_draw.shape)
    #    print(len(water_draw[:1]))
        # Po_total is the analytically predicted aggregate baseline power
        Po_total = np.sum(Po, axis=1)
        upper_limit = np.sum(self.P_wh, axis=0)

    #    print(np.argwhere(np.isnan(water_draw)))
        Po_total[Po_total > upper_limit[0]] = upper_limit


        # theta is the temperature of TCLs
        theta = np.zeros((self.N_wh, T))
        theta[:, 0] = self.theta_s_wh.reshape(-1)

        # m is the indicator of on-off state: 1 is on, 0 is off
        m = np.ones((self.N_wh, T))
        m[:int(self.N_wh*0.8), 0] = 0
        # COP scales delivered heat. Metered power remains the electrical input.
        heating_rate = (self.P_wh * self.eta).reshape(-1)

        for t in range(T - 1):
            theta[:, t+1] = (
                (1 - h/(self.C_wh * 3600) / self.R_wh).reshape(-1)
                * theta[:, t]
                + (h / (self.C_wh * 3600) / self.R_wh).reshape(-1)
                * theta_a[t]
                + (h / (self.C_wh * 3600)).reshape(-1) * heating_rate * m[:, t]
            )

            m[theta[:, t+1] > (theta_upper_wh).reshape(-1), t+1] = 0
            m[theta[:, t+1] < (theta_lower_wh).reshape(-1), t+1] = 1

            m[(theta[:, t+1] >= (theta_lower_wh).reshape(-1)) & (theta[:, t+1] <= (theta_upper_wh).reshape(-1)), t+1] = m[(theta[:, t+1] >= (theta_lower_wh).reshape(-1)) & (theta[:, t+1] <= (theta_upper_wh).reshape(-1)), t]


        theta[:, 0] = theta[:, -1]
        m[:, 0] = m[:, -1]

        # Po_total_sim is the predicted aggregate baseline power using simulations
        Po_total_sim = np.zeros((T, 1))
        Po_total_sim[0] = np.sum(m[:, 0]*(self.P_wh.reshape(-1)))

        for t in range(T - 1):
            # print t
            theta[:, t+1] = (1 - h/(self.C_wh * 3600)/self.R_wh).reshape(-1) * theta[:, t] + (h/(self.C_wh * 3600)/self.R_wh).reshape(-1)*theta_a[t] + (h/(self.C_wh*3600)).reshape(-1)*m[:, t]*heating_rate + h*4.2*water_draw[t, :].transpose() * (twat[t] -theta[:, t]) / ((self.C_wh*3600).reshape(-1))
            m[theta[:, t+1] > (theta_upper_wh).reshape(-1), t+1] = 0
            m[theta[:, t+1] < (theta_lower_wh).reshape(-1), t+1] = 1
            m[(theta[:, t+1] >= (theta_lower_wh).reshape(-1)) & (theta[:, t+1] <= (theta_upper_wh).reshape(-1)), t+1] = m[(theta[:, t+1] >= (theta_lower_wh).reshape(-1)) & (theta[:, t+1] <= (theta_upper_wh).reshape(-1)), t]
            Po_total_sim[t+1] = np.sum(m[:, t+1] * self.P_wh.reshape(-1))

        # Virtual battery parameters
        p_upper_wh1 = np.sum(self.P_wh) - Po_total_sim
        p_lower_wh1 = Po_total_sim
        # calculate hourly average data from minute output for power
        p_upper_wh1 = np.reshape(p_upper_wh1, [8760,60])			
        p_upper_wh = np.mean(p_upper_wh1, axis=1)*float(self.N)/float(self.N_wh)       
        p_lower_wh1 = np.reshape(p_lower_wh1, [8760,60])
        p_lower_wh = np.mean(p_lower_wh1, axis=1)*float(self.N)/float(self.N_wh)
        e_ul_wh = self._hourly_energy(theta)
        return p_lower_wh, p_upper_wh, e_ul_wh, wh_random_numbers

def minimize_activity(model, power, peak_sum, load, periods, floor=0, solver=None):
    """Among peak-minimizing schedules, minimize the total kWh charged and shed."""
    # CBC writes eight significant digits. Recompute each peak from the
    # usually smaller hourly changes to avoid rounding away small savings.
    measured = math.fsum(max(floor, max(load[h] + power[h].varValue for h in hours)) for hours in periods)
    roundoff = math.fsum(max(abs(power[h].varValue) for h in hours) for hours in periods) * 5e-8
    _minimize_shift(model, power, peak_sum, measured, roundoff + 1e-7 * len(periods), solver)


def _minimize_shift(model, power, objective, measured, roundoff, solver=None, peaks=()):
    for peak in peaks:
        peak.upBound = max(peak.lowBound, peak.varValue)
    limit = objective <= measured
    model += limit
    magnitude = pulp.LpVariable.dicts("AbsolutePower", power.keys(), lowBound=0)
    for h, change in power.items():
        model += magnitude[h] >= change
        model += magnitude[h] >= -change
    model.setObjective(pulp.lpSum(magnitude))
    status = model.solve(solver)
    if status == pulp.LpStatusInfeasible and peaks:
        for peak in peaks:
            peak.upBound += abs(peak.upBound) * 5e-8
        status = model.solve(solver)
    if status == pulp.LpStatusInfeasible:
        # Rounded setpoints can put the measured sum just below the LP optimum.
        limit.changeRHS(measured + roundoff)
        status = model.solve(solver)
    if status != pulp.LpStatusOptimal:
        raise RuntimeError("Minimum-activity VBAT dispatch failed: " + pulp.LpStatus[status])


# ------------------------STACKED CODE FROM PNNL----------------------------- #

def _solve_stacked(model, power, bids, eligible, *peaks):
    """Avoid arbitrary changes to the power bill when only other services have value."""
    # With no priced service the idle schedule is always optimal.
    cost = pulp.LpAffineExpression({v: c for v, c in model.objective.items() if c})
    if not cost:
        for h in eligible:
            power[h].bounds(0, 0)
            bids[h].upBound = 0
    if model.solve() != pulp.LpStatusOptimal:
        raise RuntimeError("Stacked services dispatch failed: " + pulp.LpStatus[model.status])
    if eligible and cost and set(cost).isdisjoint(power[h] for h in eligible):
        # Hold each peak separately. Rounding a large, unavoidable overload
        # penalty must not erase a much smaller regulation payment.
        held = [peak for peak in peaks if peak in cost]
        for peak in held:
            del cost[peak]
        # Only the regulation terms remain.
        terms = [v.varValue * c for v, c in cost.items()]
        roundoff = math.fsum(map(abs, terms)) * 5e-8 + 1e-7
        _minimize_shift(model, power, cost, math.fsum(terms), roundoff, peaks=held)


def gt_hourly_rates(ind, gt_demand):
    """Use the same coincident-peak prices for dispatch and billing, including ties."""
    loads = np.asarray(gt_demand, dtype=float)
    percentile = float(ind["peakPercentile"])
    if not 0 <= percentile <= 1:
        raise ValueError("Peak Percentile must be between 0 and 1.")
    threshold = np.percentile(loads, percentile * 100)
    return float(ind["electricityCost"]) * np.where(loads >= threshold, float(ind["peakMultiplier"]), 1.0)


def _arbitrage_values(data, rates):
    """Value available power in one eligible hour starting from a neutral state."""
    # A wide thermal band cannot supply more than the connected load and
    # the devices' power ratings. At negative prices the value is in charging.
    shed = np.minimum(-data["VB Power lower (kW)"], data["Load (kW)"].clip(lower=0))
    shed = np.minimum(shed, -data["VB Energy lower (kWh)"])
    charge = np.minimum(data["VB Power upper (kW)"], data["VB Energy upper (kWh)"])
    return np.maximum(shed * rates, -charge * rates)


def _regulation_values(ind, data):
    """Estimate the value of a symmetric one-hour offer from a neutral thermal state."""
    # At this hourly resolution both the kW limits and available kWh constrain the bid.
    lower = np.maximum(data["VB Power lower (kW)"], -data["Load (kW)"].clip(lower=0))
    lower = np.maximum(lower, data["VB Energy lower (kWh)"])
    upper = np.minimum(data["VB Power upper (kW)"], data["VB Energy upper (kWh)"])
    if ind["use_deferral"] == "on":
        upper = np.minimum(upper, float(ind["transformerThreshold"]) - data["Load (kW)"])
    symmetric_kw = (upper - lower).clip(lower=0) / 2
    return symmetric_kw * (data["Reg-up Price ($/MW)"] + data["Reg-dn Price ($/MW)"]) / 1000


def _eligible_hours(ind, data, profits, limit):
    """Reserve hours needed for deferral before ranking optional hours by value."""
    if not 0 <= limit <= len(profits):
        raise ValueError("Dispatch Limit must be between zero and the number of input hours.")
    if "on" not in (ind["use_deferral"], ind["use_arbitrage"], ind["use_regulation"]):
        return set()
    overloads = {}
    if ind["use_deferral"] == "on":
        excess = data["Load (kW)"] - float(ind["transformerThreshold"])
        can_shed = data["VB Power lower (kW)"] < 0
        # The objective penalizes the largest overload. If the hour budget
        # runs out, reducing a smaller load cannot bring that peak down.
        overloads = excess[(excess > 0) & can_shed].to_dict()
        if not overloads and "on" not in (ind["use_arbitrage"], ind["use_regulation"]):
            return set()
    ranked = sorted(profits, key=lambda row: (overloads.get(row["Hour"], 0), row["Profit"]), reverse=True)
    return {row["Hour"] for row in ranked[:limit]}


def _deferral_peak(ind, model, data, power, reg_dn):
    """Reserve transformer headroom for a load-increasing regulation call."""
    threshold = float(ind["transformerThreshold"])
    # The tariff still bills scheduled load. For deferral, penalize overload
    # during a full call, leaving any spare capacity below the limit usable.
    # An unavoidable overload must not make the entire schedule infeasible.
    # Express the penalty in excess kW. A rounded absolute peak can swamp
    # small reserve payments when comparing equal-value schedules.
    excess = pulp.LpVariable("DeferralExcess", lowBound=0)
    for hour, load in data["Load (kW)"].items():
        model += excess >= (load - threshold) + power[hour] + reg_dn[hour]
    return excess


def run_fhec(ind, gt_demand, Input):
    
    """
    Run the fhec workflow and return its results.
    """
    use_hour = int(ind["userHourLimit"]) # number of VB use hours specified by the user
    epsilon  = 1 #float(ind["energyReserve"]) # energy reserve parameter, range: 0 - 1

    # Input uses one-based hour labels. Pair each hourly price with the corresponding row.
    rates = dict(zip(Input.index, gt_hourly_rates(ind, gt_demand)))

    # VB model parameters
    C = float(ind["capacitance"]) # thermal capacitance
    R = float(ind["resistance"]) # thermal resistance
    deltaT = 1
    alpha = math.exp(-deltaT/(C*R)) # hourly self discharge rate

    E_0 = 0 # VB initial energy state

    arbitrage_option = ind["use_arbitrage"] == "on"
    regulation_option = ind["use_regulation"] == "on"
    deferral_option = ind["use_deferral"] == "on"
    
    arbitrage_value = _arbitrage_values(Input, pd.Series(rates)) if arbitrage_option else None
    regulation_value = _regulation_values(ind, Input) if regulation_option else None
    use_prft = []
    for hour in Input.index:
        temp = 0
        if arbitrage_option:
            temp += arbitrage_value.loc[hour]
        if regulation_option:
            temp += regulation_value.loc[hour]
        use_prft.append({'Hour': hour, 'Profit': temp})
    
    use_list = _eligible_hours(ind, Input, use_prft, use_hour)
    
    ###############################################################################

    # start demand charge reduction LP problem
    model = pulp.LpProblem("Demand charge minimization problem FHEC-Knievel", pulp.LpMinimize)

    # decision variable of VB charging power; dim: 8760 by 1
    VBpower = pulp.LpVariable.dicts("ChargingPower", ((hour) for hour in Input.index))
    # set bound
    for hour in Input.index:
        if hour in use_list:
            # Flexible demand cannot create exports or deepen an existing export.
            VBpower[hour].lowBound = max(Input.loc[hour, "VB Power lower (kW)"], -max(0, Input.loc[hour, "Load (kW)"]))
            VBpower[hour].upBound  = Input.loc[hour, "VB Power upper (kW)"]
        if hour not in use_list:
            VBpower[hour].lowBound = 0
            VBpower[hour].upBound  = 0
    
    # decision variable of VB energy state; dim: 8760 by 1
    VBenergy = pulp.LpVariable.dicts("EnergyState", ((hour) for hour in Input.index))
    # set bound
    for hour in Input.index:
        VBenergy[hour].lowBound = Input.loc[hour, "VB Energy lower (kWh)"]
        VBenergy[hour].upBound  = Input.loc[hour, "VB Energy upper (kWh)"]
    
    # decision variable: hourly regulation up capacity; dim: 8760 by 1
    reg_up = pulp.LpVariable.dicts("hour reg up", ((hour) for hour in Input.index), lowBound=0)
    # decision variable: hourly regulation dn capacity; dim: 8760 by 1
    reg_dn = pulp.LpVariable.dicts("hour reg dn", ((hour) for hour in Input.index), lowBound=0)
    for hour in Input.index:
        if hour not in use_list:
            reg_up[hour].upBound = 0
            reg_dn[hour].upBound = 0

    # Charge each hour exactly once at its own rate.
    objective = pulp.LpAffineExpression()
    if arbitrage_option:
        objective += pulp.lpSum(rates[h] * (Input.loc[h, "Load (kW)"] + VBpower[h]) for h in Input.index)
    if regulation_option:
        objective -= pulp.lpSum((Input.loc[h, "Reg-up Price ($/MW)"] * reg_up[h]
                                + Input.loc[h, "Reg-dn Price ($/MW)"] * reg_dn[h]) / 1000 for h in Input.index)
    deferral_peak = None
    if deferral_option:
        deferral_peak = _deferral_peak(ind, model, Input, VBpower, reg_dn)
        objective += 1E03 * deferral_peak
    model += objective

    # VB energy state as a function of VB power
    for hour in Input.index:
        if hour==1:
            model += VBenergy[hour] == alpha*E_0 + VBpower[hour]*deltaT
        else:
            model += VBenergy[hour] == alpha*VBenergy[hour-1] + VBpower[hour]*deltaT
    
    # hourly regulation constraints
    for hour in Input.index:
        if regulation_option:
            model += reg_up[hour] == reg_dn[hour] # regulation balance
            # A full regulation call must fit alongside scheduled dispatch.
            model += VBpower[hour] - reg_up[hour] >= VBpower[hour].lowBound
            model += VBpower[hour] + reg_dn[hour] <= VBpower[hour].upBound
            model += VBenergy[hour] - epsilon*reg_up[hour]*deltaT >= VBenergy[hour].lowBound
            model += VBenergy[hour] + epsilon*reg_dn[hour]*deltaT <= VBenergy[hour].upBound
        else:
            model += reg_up[hour] == 0
            model += reg_dn[hour] == 0
    
    _solve_stacked(model, VBpower, reg_up, use_list, deferral_peak)

    ###############################################################################
    
    use_hour_indicator = []
    for hour in Input.index:
        if VBpower[hour].varValue != 0 or reg_up[hour].varValue != 0:
            use_hour_indicator.append({'Hour': hour, 'Use': 1})
        else:
            use_hour_indicator.append({'Hour': hour, 'Use': 0})
    
    output = []
    for hour in Input.index:
        var_output = {
            'Hour': hour,
            'VB energy (kWh)': VBenergy[hour].varValue,
            'VB power (kW)': VBpower[hour].varValue,
            'Load (kW)': Input.loc[hour, "Load (kW)"],
            'Net load (kW)': VBpower[hour].varValue + Input.loc[hour, "Load (kW)"],
            'Hour used': use_hour_indicator[hour-1]['Use']
        }
        if regulation_option:
            var_regulation = {'Regulation (kW)': reg_up[hour].varValue}
            var_output.update(var_regulation)
        output.append(var_output)
    
    output_df = pd.DataFrame.from_records(output)
    
    # output_df.to_csv('fhec_output.csv', index=False)
    
    return output_df

def run_okec(ind, Input):

    # Input.to_csv('okec_input.csv', index=False)
    
    """
    Run the okec workflow and return its results.
    """
    use_hour = int(ind["userHourLimit"]) # number of VB use hours specified by the user
    epsilon  = 1 #float(ind["energyReserve"]) # energy reserve parameter, range: 0 - 1

    okec_peak_charge = float(ind["annual_peak_charge"]) # annual peak demand charge $100/kW
    okec_avg_demand_charge = float(ind["avg_demand_charge"]) # $120/kW
    okec_fuel_charge = float(ind["fuel_charge"]) # total energy $/kWh

    # VB model parameters
    C = float(ind["capacitance"]) # thermal capacitance
    R = float(ind["resistance"]) # thermal resistance
    deltaT = 1
    alpha = math.exp(-deltaT/(C*R)) # hourly self discharge rate

    E_0 = 0 # VB initial energy state

    arbitrage_option = ind["use_arbitrage"] == "on"
    regulation_option = ind["use_regulation"] == "on"
    deferral_option = ind["use_deferral"] == "on"
    
    # The eligibility screen must value the same tariff components as the LP.
    hourly_rate = okec_avg_demand_charge / len(Input) + okec_fuel_charge * deltaT
    peak = Input["Load (kW)"].max()
    arbitrage_value = _arbitrage_values(Input, hourly_rate) if arbitrage_option else None
    regulation_value = _regulation_values(ind, Input) if regulation_option else None
    use_prft = []
    for hour in Input.index:
        temp = 0
        if arbitrage_option:
            temp += arbitrage_value.loc[hour]
            if Input.loc[hour, "Load (kW)"] == peak:
                shed = min(peak, -Input.loc[hour, "VB Power lower (kW)"], -Input.loc[hour, "VB Energy lower (kWh)"])
                temp += okec_peak_charge * max(0, shed)
        if regulation_option:
            temp += regulation_value.loc[hour]
        use_prft.append({'Hour': hour, 'Profit': temp})
    
    use_list = _eligible_hours(ind, Input, use_prft, use_hour)
    # start demand charge reduction LP problem
    model = pulp.LpProblem("Demand charge minimization problem OKEC-Buffett", pulp.LpMinimize)

    # decision variable of VB charging power; dim: 8760 by 1
    VBpower = pulp.LpVariable.dicts("ChargingPower", ((hour) for hour in Input.index))
    # set bound
    for hour in Input.index:
        if hour in use_list:
            # Flexible demand cannot create exports or deepen an existing export.
            VBpower[hour].lowBound = max(Input.loc[hour, "VB Power lower (kW)"], -max(0, Input.loc[hour, "Load (kW)"]))
            VBpower[hour].upBound  = Input.loc[hour, "VB Power upper (kW)"]
        if hour not in use_list:
            VBpower[hour].lowBound = 0
            VBpower[hour].upBound  = 0
    
    # decision variable of VB energy state; dim: 8760 by 1
    VBenergy = pulp.LpVariable.dicts("EnergyState", ((hour) for hour in Input.index))
    # set bound
    for hour in Input.index:
        VBenergy[hour].lowBound = Input.loc[hour, "VB Energy lower (kWh)"]
        VBenergy[hour].upBound  = Input.loc[hour, "VB Energy upper (kWh)"]
    
    # Cost depends on the change from the original annual import peak.
    baseline = max(0, peak)
    PeakDemand = pulp.LpVariable("annual peak change", lowBound=-baseline)
    
    # decision variable: hourly regulation up capacity; dim: 8760 by 1
    reg_up = pulp.LpVariable.dicts("hour reg up", ((hour) for hour in Input.index), lowBound=0)
    # decision variable: hourly regulation dn capacity; dim: 8760 by 1
    reg_dn = pulp.LpVariable.dicts("hour reg dn", ((hour) for hour in Input.index), lowBound=0)
    for hour in Input.index:
        if hour not in use_list:
            reg_up[hour].upBound = 0
            reg_dn[hour].upBound = 0

    # The average-demand and fuel charges both scale with the sum of hourly net load.
    objective = pulp.LpAffineExpression()
    if arbitrage_option:
        objective += okec_peak_charge * PeakDemand
        objective += hourly_rate * pulp.lpSum(Input.loc[h, "Load (kW)"] + VBpower[h] for h in Input.index)
    if regulation_option:
        objective -= pulp.lpSum((Input.loc[h, "Reg-up Price ($/MW)"] * reg_up[h]
                                + Input.loc[h, "Reg-dn Price ($/MW)"] * reg_dn[h]) / 1000 for h in Input.index)
    deferral_peak = None
    if deferral_option:
        deferral_peak = _deferral_peak(ind, model, Input, VBpower, reg_dn)
        objective += 1E03 * deferral_peak
    model += objective

    # VB energy state as a function of VB power
    for hour in Input.index:
        if hour==1:
            model += VBenergy[hour] == alpha*E_0 + VBpower[hour]*deltaT
        else:
            model += VBenergy[hour] == alpha*VBenergy[hour-1] + VBpower[hour]*deltaT
    
    # hourly regulation constraints
    for hour in Input.index:
        if regulation_option:
            model += reg_up[hour] == reg_dn[hour] # regulation balance
            # A full regulation call must fit alongside scheduled dispatch.
            model += VBpower[hour] - reg_up[hour] >= VBpower[hour].lowBound
            model += VBpower[hour] + reg_dn[hour] <= VBpower[hour].upBound
            model += VBenergy[hour] - epsilon*reg_up[hour]*deltaT >= VBenergy[hour].lowBound
            model += VBenergy[hour] + epsilon*reg_dn[hour]*deltaT <= VBenergy[hour].upBound
        else:
            model += reg_up[hour] == 0
            model += reg_dn[hour] == 0
    
    # extra constraints
    for hour in Input.index:
        model += PeakDemand >= (Input.loc[hour, "Load (kW)"] - baseline) + VBpower[hour]
    
    _solve_stacked(model, VBpower, reg_up, use_list, deferral_peak, PeakDemand)

    ###############################################################################
    
    use_hour_indicator = []
    for hour in Input.index:
        if VBpower[hour].varValue != 0 or reg_up[hour].varValue != 0:
            use_hour_indicator.append({'Hour': hour, 'Use': 1})
        else:
            use_hour_indicator.append({'Hour': hour, 'Use': 0})
    
    output = []
    for hour in Input.index:
        var_output = {
            'Hour': hour,
            'VB energy (kWh)': VBenergy[hour].varValue,
            'VB power (kW)': VBpower[hour].varValue,
            'Load (kW)': Input.loc[hour, "Load (kW)"],
            'Net load (kW)': VBpower[hour].varValue + Input.loc[hour, "Load (kW)"],
            'Hour used': use_hour_indicator[hour-1]['Use']
        }
        if regulation_option:
            var_regulation = {'Regulation (kW)': reg_up[hour].varValue}
            var_output.update(var_regulation)
        output.append(var_output)
    
    output_df = pd.DataFrame.from_records(output)
    return output_df

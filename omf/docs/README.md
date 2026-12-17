### Introduction

The Open Modeling Framework (OMF) is a set of Python libraries for simulating power systems behavior with an emphasis on cost-benefit analysis of emerging technologies: distributed generation, storage, networked controls, etc.

The OMF has an easy-to-use web frontend. You can run it yourself or use the free and public site at https://omf.coop.

### Getting Started

* [**Create an account on omf.coop and look at the example models**](https://omf.coop/)
* [**Using model file inputs**](./Other-~-File-Inputs.md): choose, view, edit and clear the data files a model reads.
* A [**video overview**](https://drive.google.com/file/d/1vBv2nmYjUtIiBgowrpg0An68QHd0p3GL/view) of the OMF.

### Models available from New Model

The six featured studies cover common co-op decisions. **Beta** studies offer additional analyses. Check their assumptions against local data before using the results.

* [anomalyDetector](./Models-~-anomalyDetector.md) · Beta
* [circuitRealTime](./Models-~-circuitRealTime.md) · Beta
* [commsBandwidth](./Models-~-commsBandwidth.md) · Beta
* [cvrDynamic](./Models-~-cvrDynamic.md) · Beta
* [demandResponse](./Models-~-demandResponse.md)
* [derInterconnection](./Models-~-derInterconnection.md) · Beta
* [disaggregation](./Models-~-disaggregation.md) · Beta
* [evInterconnection](./Models-~-evInterconnection.md) · Beta
* [feederFlexibility](./Models-~-feederFlexibility.md) · Beta
* [feederQuality](./Models-~-feederQuality.md) · Beta
* [forecastLoad](./Models-~-forecastLoad.md) · Beta
* [hostingCapacity](./Models-~-hostingCapacity.md)
* [hostingExpansion](./Models-~-hostingExpansion.md) · Beta
* [largeLoad](./Models-~-largeLoad.md) · Beta
* [measurementVerification](./Models-~-measurementVerification.md) · Beta
* [microgridDesign](./Models-~-microgridDesign.md) · Beta
* [outageResilience](./Models-~-outageResilience.md)
* [phaseBalance](./Models-~-phaseBalance.md) · Beta
* [phaseId](./Models-~-phaseId.md) · Beta
* [pvWatts](./Models-~-pvWatts.md) · Beta
* [resourcePlanning](./Models-~-resourcePlanning.md) · Beta
* [rfCoverage](./Models-~-rfCoverage.md) · Beta
* [smartSwitching](./Models-~-smartSwitching.md) · Deprecated
* [solarCashflow](./Models-~-solarCashflow.md) · Beta
* [solarConsumer](./Models-~-solarConsumer.md) · Beta
* [solarEngineering](./Models-~-solarEngineering.md) · Beta
* [solarFinancial](./Models-~-solarFinancial.md) · Beta
* [storagePeakShave](./Models-~-storagePeakShave.md)
* [transformerPairing](./Models-~-transformerPairing.md) · Beta
* [transmission](./Models-~-transmission.md) · Beta
* [vbatDispatch](./Models-~-vbatDispatch.md) · Beta
* [voltageDrop](./Models-~-voltageDrop.md)
* [weatherPull](./Models-~-weatherPull.md) · Beta
* [workPlan](./Models-~-workPlan.md)

### Archived model names

OMF opens saved studies with the current model listed below. In Python, import the current model from `omf.models`. To look up a saved study, use `from omf import models`. Then `models.get_model(inputs["modelType"])` returns its current module or `None` for an unknown type. Pass the original inputs to that module so it can select the saved analysis mode.

| Saved name | Current model |
| --- | --- |
| cvrStatic | cvrDynamic |
| derConsumer | derUtilityCost |
| faultAnalysis | voltageDrop |
| forecastTool | forecastLoad |
| gridlabMulti | [solarEngineering, Compare feeders](./Models-~-gridlabMulti.md) |
| microgridControl | restoration |
| solarSunda | solarFinancial |
| storageArbitrage, storageDeferral | storagePeakShave |
| vbatStacked | vbatDispatch |

### Models outside the New Model menu

**Retired models.** You can still open and rerun saved [newResDist](./Models-~-newResDist.md) and [outageCost](./Models-~-outageCost.md) studies with their original models. For new feeder outage studies, choose [outageResilience](./Models-~-outageResilience.md).

These guides cover existing studies and development work. Some models require additional software or have limited functionality. Check the guide before using their results.

* [cyberInverters](./Models-~-cyberInverters.md)
* [derUtilityCost](./Models-~-derUtilityCost.md)
* [evRange](./Models-~-evRange.md)
* [networkStructure](./Models-~-networkStructure.md)
* [resilientCommunity](./Models-~-resilientCommunity.md)
* [restoration](./Models-~-restoration.md)
* [solarDisagg](./Models-~-solarDisagg.md)
* [wildfireAnticipation](./Models-~-wildfireAnticipation.md)
* [wteFeasibility](./Models-~-wteFeasibility.md)

### Cooperative case studies

* [MoHCA and hosting capacity](https://www.cooperative.com/topics/data-analytics/Pages/MOHCA-Hosting-Capacity-AMI.aspx) explains how co-ops can use smart meter readings to estimate hosting capacity. Try the AMI option in [hostingCapacity](./Models-~-hostingCapacity.md).
* [CIDER field demonstration](https://www.cooperative.com/news/pages/nreca-picks-five-electric-co-ops-to-test-derms-grid-reliability-solution.aspx) describes how participating co-ops planned to coordinate distributed energy resources for grid reliability.
* [MicrogridUP](https://www.cooperative.com/programs-services/bts/microgrid-up/Pages/default.aspx) covers microgrid planning for resilience. See [microgridDesign](./Models-~-microgridDesign.md) for equipment sizing and costs.

### Other Tools in the OMF

* [Windmil Data Import](./Other-~-Windmil-Data-Import.md)
* [Forecast Based Dispatch](./Other-~-Forecast-Based-Dispatch.md)
* [GIS Feeder Editor](./Other-~-gridEdit.md)
* [Load Profile Effect on CVR](./Other-~-Load-Profile-effect-on-CVR.md)
* [Weather Data](./Other-~-Weather-Data.md)

### Developer Documentation

* [Architecture Notes](./Dev-~-Architecture-Notes.md)
* [How to Create Your First Model Type](./Dev-~-How-to-Create-Your-First-Model-Type.md)
* [How to Debug a Gridlab Model](./Dev-~-How-to-Debug-a-Gridlab-Model.md)
* [HTTP API Container](./Dev-~-HTTP-API-Container.md)
* [Installation Instructions](./Dev-~-Installation-Instructions.md)
* [Mac OS X GLD Install Instructions](./Dev-~-Mac-OS-X-GLD-Install-Instructions.md)
* [Packaging the OMF for Distribution](./Dev-~-Packaging-the-OMF-for-Distribution.md)

### Example Screenshots

![](./images/mapEditor_overview.png)
![](./images/readme_distributionPower.png)
![](./images/readme_financialModeling.png)
![](./images/readme_transmissionPowerflow.png)

### Support

The core OMF framework was built with the help of the DOE Office of Electricity (OE). Since then it has been used to support research by the DOE Office of Energy Efficiency and Renewable Energy (EERE), Advanced Research Projects Agency - Energy (ARPA-E) NODES, GRIDDATA and OPEN2013 programs, and multiple projects in the DOE Grid Modernization Laboratory Consortium (GMLC).

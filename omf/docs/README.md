### Introduction

The Open Modeling Framework (OMF) is a set of Python libraries for simulating power systems behavior with an emphasis on cost-benefit analysis of emerging technologies: distributed generation, storage, networked controls, etc.

The OMF has an easy-to-use web frontend. You can run it yourself or use the free and public site at https://omf.coop.

### Getting Started

* [**Create an account on omf.coop and look at the example models**](https://omf.coop/)
* [**Using model file inputs**](./Other-~-File-Inputs.md): choose, view, edit and clear the data files a model reads.
* A [**video overview**](https://drive.google.com/file/d/1vBv2nmYjUtIiBgowrpg0An68QHd0p3GL/view) of the OMF.

### Models available from New Model

Choose a question on the home page to start a featured study. The **New Model** menu also offers the full list below.

* [anomalyDetector](./Models-~-anomalyDetector.md)
* [circuitRealTime](./Models-~-circuitRealTime.md)
* [commsBandwidth](./Models-~-commsBandwidth.md)
* [cvrDynamic](./Models-~-cvrDynamic.md)
* [demandResponse](./Models-~-demandResponse.md)
* [derInterconnection](./Models-~-derInterconnection.md)
* [evInterconnection](./Models-~-evInterconnection.md)
* [forecastLoad](./Models-~-forecastLoad.md)
* [gridlabMulti](./Models-~-gridlabMulti.md)
* [hostingCapacity](./Models-~-hostingCapacity.md)
* [hostingExpansion](./Models-~-hostingExpansion.md)
* [microgridDesign](./Models-~-microgridDesign.md)
* [outageCost](./Models-~-outageCost.md)
* [phaseBalance](./Models-~-phaseBalance.md)
* [phaseId](./Models-~-phaseId.md)
* [pvWatts](./Models-~-pvWatts.md)
* [rfCoverage](./Models-~-rfCoverage.md)
* [smartSwitching](./Models-~-smartSwitching.md)
* [solarCashflow](./Models-~-solarCashflow.md)
* [solarConsumer](./Models-~-solarConsumer.md)
* [solarEngineering](./Models-~-solarEngineering.md)
* [solarFinancial](./Models-~-solarFinancial.md)
* [storagePeakShave](./Models-~-storagePeakShave.md)
* [transformerPairing](./Models-~-transformerPairing.md)
* [transmission](./Models-~-transmission.md)
* [vbatDispatch](./Models-~-vbatDispatch.md)
* [voltageDrop](./Models-~-voltageDrop.md)
* [weatherPull](./Models-~-weatherPull.md)
* [workPlan](./Models-~-workPlan.md)

### Models outside the New Model menu

These guides cover existing studies and development work. Some models require additional software or have limited functionality. Check the guide before using their results.

* [cyberInverters](./Models-~-cyberInverters.md)
* [derUtilityCost](./Models-~-derUtilityCost.md)
* [disaggregation](./Models-~-disaggregation.md)
* [evRange](./Models-~-evRange.md)
* [networkStructure](./Models-~-networkStructure.md)
* [newResDist](./Models-~-newResDist.md)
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

# -*- coding: utf-8 -*-
"""
Run Sandia meter-to-transformer pairing correction and error-identification algorithms.

BSD 3-Clause License

Copyright 2021 National Technology & Engineering Solutions of Sandia, LLC (NTESS). Under
the terms of Contract DE-NA0003525 with NTESS, the U.S. Government retains certain
rights in this software.

Redistribution and use in source and binary forms, with or without modification, are
permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notice, this   list of
conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright notice,   this list
of conditions and the following disclaimer in the documentation   and/or other materials
provided with the distribution.

* Neither the name of the copyright holder nor the names of its   contributors may be
used to endorse or promote products derived from   this software without specific prior
written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY
EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL
THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT
OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.



This file contains the primary functions to accomplish the meter to transformer pairing
task.

Function List:     - RankFlaggingBySweepingThreshold     - CCTransErrIdent     -
AdjustDistFromThresholdCompMatrix_Distance     - CorrectFlaggedTransErrors




"""



import networkx as nx
import numpy as np
from copy import deepcopy


def RankFlaggingBySweepingThreshold(transLabelsInput,notMemberThresholdVector,ccMatrix):
    """     This function takes a vector of possible threshold values (probably correlation
            coefficients) and creates a ranked list of flagged transformers based on which
            had relatively lower cc values when they were flagged.
            
            Parameters
            ---------
                transLabelsInput: numpy array of float (1,customers) - the transformer
                    label for each customer
                notMemberThresholdVector: list of float - the list of possible
                    thresholds below which customers are considered not on 
                    the same transformer
                ccMatrix: numpy array of float (customers,customers) - the array
                    of pairwise correlation coefficients.
            Returns
            -------
                allflaggedTrans: list of list of int - each entry in the list
                    contains the list of flagged transformers for that 
                    threshold value.  This allows identification of the
                    threshold value responsible for flagging each 
                    transformer
                allNumFlagged: list of int - the number of flagged transformers
                    for each threshold value.  The length of this list will
                    match the length of notMemberThresholdVector
                rankedFlaggedTrans: list of int - a ranked list containing all
                    flagged transformers over all threshold values. Values at 
                    the beginning of the list had relatively lower cc threshold
                    values when they were flagged.
                rankedTransThresholds: list of float - a list of thresholds that
                    correspond in index to rankedFlaggedTrans denoting which
                    CC threshold flagged that transformer
            """    
    
    allFlaggedTrans = []
    allNumFlagged = []
    # Run through each threshold value
    for thresholdCtr in range(0,len(notMemberThresholdVector)):
        notMemberThreshold = notMemberThresholdVector[thresholdCtr]
        flaggedTrans = CCTransErrIdent(transLabelsInput,notMemberThreshold,ccMatrix)
        allFlaggedTrans.append(flaggedTrans)
        allNumFlagged.append(len(flaggedTrans))
    # End of thresholdCtr for loop
    
    rankedFlaggedTrans = []
    rankedTransThresholds = []
    # Create a ranking of the flagged results
    for thresholdCtr in range(0,len(notMemberThresholdVector)):
        currFlagging = allFlaggedTrans[thresholdCtr]
        currFlagging = set(currFlagging)
        # Remove transformers that were previously flagged and then update the ranked list with the newly flagged transformers
        currFlagging.difference_update(set(rankedFlaggedTrans))
        currFlagging = sorted(currFlagging)
        for newCtr in range(0,len(currFlagging)):
            rankedFlaggedTrans.append(currFlagging[newCtr])
            rankedTransThresholds.append(notMemberThresholdVector[thresholdCtr])
        
    return allFlaggedTrans, allNumFlagged, rankedFlaggedTrans, rankedTransThresholds
# End of RankFlaggingBySweepingThreshold function


def CCTransErrIdent(transLabelsInput,notMemberThreshold,ccMatrix):
    """ This function uses the correlation coefficients to detect errors in 
        transformer groupings.  This is simply used to flag customers as potential
        errors.
            
            Parameters
            ---------
                transLabelsInput: numpy array of float (1,customers) - the transformer
                    label for each customer
                notMemberThreshold: float - the threshold below which customers
                    are considered not on the same transformer
                ccMatrix: numpy array of float (customers,customers) - the array
                    of pairwise correlation coefficients.
            Returns
            -------
                flaggedCust: list of int - the list of indices of the flagged 
                    customers
                
            """    
            
    transUnique = np.unique(transLabelsInput)
    flaggedTrans = []
    for transCtr in range(0,transUnique.shape[0]):
        currentTrans = transUnique[transCtr]
        currentIndices = np.where(transLabelsInput==currentTrans)[1]
        if len(currentIndices)!=1:
            for indexCtr in range(0,len(currentIndices)):
                currentCust = currentIndices[indexCtr]
                currentCC=ccMatrix[currentCust,currentIndices]
                compIndices = np.where(currentCC<notMemberThreshold)[0]
                if compIndices.shape[0] > 0:
                    flaggedTrans.append(currentTrans)
    flaggedTrans=np.unique(flaggedTrans)
    return flaggedTrans
# End of CCTransErrIdent

##############################################################################
#
#       AdjustDistFromThreshold
#
def AdjustDistFromThreshold(compMatrix,matrix2Adjust,threshold,replacementValue):
    ''' Uses the specified threshold of the comparison matrix to replace values
        in a second matrix.Values less than 0 in the matrix2Adjust are replaced.
        For example, the way this is usually used is if the comparison matrix
        is the MSE matrix and the threshold is 0.2, then for any cell in the MSE 
        matrix with a higher mse than 0.2, the corresponding cell in the second matrix, 
        for example, the reactance distance matrix, is set to the replacement value which is 
        usually a very high value. Effectively this function filters a matrix, like the 
        reactance distance matrix, by high values in the MSE matrix. Values less
        than 0 in the reactance distance matrix are known to be bad values.
        
          Parameters
            ---------
                compMatrix: numpy array of float (1,customers) - the matrix 
                    containing the values used as a threshold to remove values
                    from matrix2Adjust.  This matrix must be a 'distance'-type
                    matrix.  Often this is the pairwise MSE matrix containing
                    the mean-squared error results from a pairwise regression
                    formulation
                matrix2Adjust: numpy array of float (1, customers) - the second matrix
                                that will have values replaced.
                threshold: float - value used to flag values in the comparison matrix above
                                    the threshold for which the corresponding cells in 
                                    matrix2Adjust will be replaced by a given replacement value.
                replacementValue: float - value used to replace flagged cells in matrix2Adjust
                    In the meter to transformer pairing task this is often set to the
                    max value in the matrix2Adjust field, so that the value is 
                    discarded, but remains within the range of the variable
                    
            Returns
            -------
                adjustedMatrix: numpy array of float (1, customers) - the final matrix adjusted
                                by replacing the cells in matrix2Adjust corresponding with the 
                                thresholded cells from compMatrix with a given replacement value.
            
        '''
    
    # Adjust matrix2Adjust (reactance distance) based on a threshold value for compMatrix (mse Matrix)
    #Intuitively this is setting pairs with mse values to high distance for better separation 
    
    adjustedMatrix = deepcopy(matrix2Adjust)
    for rowCtr in range(0,compMatrix.shape[0]):
        for colCtr in range(0,compMatrix.shape[0]):
            if not np.isfinite(compMatrix[rowCtr,colCtr]) or compMatrix[rowCtr,colCtr] > threshold:
                adjustedMatrix[rowCtr,colCtr] =  replacementValue               
            if adjustedMatrix[rowCtr,colCtr] < 0:
                adjustedMatrix[rowCtr,colCtr] = replacementValue
    return adjustedMatrix
# End of AdjustDistFromThreshold
            


               
###############################################################################
#
#           CorrectFlaggedTransErrors

def _requireFits(flagged, mse, ids):
    """A meter with no estimable pair cannot be identified as a singleton."""
    usable = np.isfinite(mse)
    np.fill_diagonal(usable, False)
    missing = np.flatnonzero(flagged & ~usable.any(axis=1))
    if len(missing):
        raise ValueError("No usable pairwise power regression for " +
                         ", ".join(ids[i] for i in missing[:10]) +
                         ". Check overlapping power readings and reactive current variation.")


def CorrectFlaggedTransErrors(flaggedTrans,transLabelsInput,custIDInput,
                              ccMatrix,notMemberThreshold, mseMatrix,
                              xDistAdjusted,reactanceThreshold=0.046):
    """ This function takes a list of flagged transformers and produces a list
        of predicted customer labeling errors and a prediction for the correct
        labeling
            
            Parameters
            ---------
                flaggedTrans: list of flagged transformers
                transLabelsInput: numpy array of float (1,customers) - the transformer
                    label for each customer
                custIDInput: list of str - the customer ID's
                ccMatrix: numpy array of float (customers,customers) - the 
                    matrix of pairwise correlation coefficients
                notMemberThreshold: float - the threshold for flagging customers as not
                    being connected to the same transformer as another customer
                mseMatrix: numpy array of float (customers,customers) - the 
                    mse values from a pairwise linear regression
                xDistAdjusted: numpy array of float (customers,customers) - the
                    reactance distance, adjusted by the r-squared values
                reactanceThreshold: float - the threshold for considering a 
                    customer to be the only customer on a transformer. The
                    default value of 0.046 which was determined as an average
                    value for reactance across two transformers.
            Returns
            -------
                predictedTransLabels: numpy array of int (1,customers) - the 
                    predicted transformer labels for each customer. 'New' labels
                    are given by negative labels.  Those should reflect correct
                    transformer groupings but not the original labels themselves.
                allChangedIndices: list of lists of int - each entry in the 
                    list is the list of indices which changed under each
                    successive flagged transformer 
                allChangedOrgTrans: list of lists of int - each entry in the
                    list is the list of the original transformer label for 
                    customers which changed their label
                allChangedpredTrans: list of lists of int - each entry in the
                    list is the list of the predicted transformer label
                    for each customer which changed their label.  'New' 
                    transformer labels will be negative.  Thus the customer
                    groupings should match physical transformers but the 
                    utility label is to be determined.
                
            """    
            
    _requireFits(np.isin(transLabelsInput[0], flaggedTrans), mseMatrix, custIDInput)
    newTransLabel = -1
    predictedTransLabels = deepcopy(transLabelsInput)
    allChangedIndices = []
    allChangedOrgTrans = []
    allChangedPredTrans = []
    # Loop through each flagged transformer
    for flaggedCtr in range(0,len(flaggedTrans)):
        currentTrans = flaggedTrans[flaggedCtr]
        flaggedIndices = np.where(transLabelsInput == currentTrans)[1]
        correlations = ccMatrix[np.ix_(flaggedIndices, flaggedIndices)]
        pupMatrix = correlations >= notMemberThreshold

        # Evaluate each customer and assign a predicted transformer label
        for custCtr in range(0,len(flaggedIndices)):
            # If the predicted label is negative, then this customer has already been dealt with
            if predictedTransLabels[0,flaggedIndices[custCtr]] < 0:
                continue
            # Do not treat unavailable neighbors as either matches or mismatches.
            observed = np.count_nonzero(np.isfinite(correlations[custCtr]))
            if observed <= 1:
                continue
            pairedIndices = np.flatnonzero(pupMatrix[custCtr])
            distances = xDistAdjusted[flaggedIndices[custCtr], :]
            nearby = np.flatnonzero(distances < reactanceThreshold)
            
            if len(pairedIndices) == 1:
                # The diagonal includes the customer itself.
                predictedTransLabels[0, nearby] = newTransLabel
                newTransLabel -= 1
            elif len(pairedIndices) <= observed / 2:
                if np.any(transLabelsInput[0, nearby] != currentTrans):
                    group = nearby
                else:
                    group = flaggedIndices[pairedIndices]
                predictedTransLabels[0, group] = newTransLabel
                newTransLabel -= 1
        changeIndices = np.where(predictedTransLabels != transLabelsInput)[1]
        allChangedIndices.append(changeIndices)
        allChangedOrgTrans.append(transLabelsInput[0,changeIndices])
        allChangedPredTrans.append(predictedTransLabels[0,changeIndices])

    return predictedTransLabels,allChangedIndices,allChangedOrgTrans,allChangedPredTrans
# End of CorrectFlaggedTransErrors



###############################################################################
#
#                       CorrectFlaggedTransformers_WithDist
#

def CorrectFlaggedTransformers_WithDist(mseMatrixInput, ccMatrix,
                                                    ccThresh,
                                                    flaggedTransInput,custIDInput, 
                                                    transLabelsOriginal,
                                                    distMatrix=-1,
                                                    useDistFlag=False,
                                                    distThreshold=-1,
                                                    transStrInput=-1,
                                                    saveFlag=True,
                                                    savePath=-1):
    """ This function takes a list of flagged transformers and a pairwise mse
            matrix.  Customers on flagged transformers are paired with the
            customer/transformer dictated by the minimum pairwise MSE value 
            for each customer. Distance limits apply to individual matches.
            Resolve the final groups after finding all matches.
            
            Parameters
            ---------
                mseMatrixInput: numpy array of float (customers,customers) - the
                    mse values from a pairwise regression for each customer
                ccMatrix: ndarray of float (customers,customers) - the
                    pairwise correlation coefficient matrix for each customer
                ccThresh:  float - the threshold for the correlation coefficients
                    pairs with CC less than this threshold will not be considered
                    on the same  transformer
                flaggedTransInput: list of int - the list of flagged 
                    transformers
                custIDInput: list of str - the list of customer IDs
                transLabelsOriginal: numpy array of int (1,customers) - the 
                    original numeric transformer labels for each customer.  
                    These labels likely contain labeling errors 
                distMatrix: ndarray of float (customers,customers) - the 
                    pairwise distances between each customer.  The units of 
                    this must match the units of distThresh
                useDistFlag: boolean - a flag to include the distance threshold
                    or not.  Its difficult to incorporate the distance 
                    information with the synthetic data.  The default is 
                    False
                distThresh: float - a distance threshold.  Transformer which 
                    are too far away will not be considered a possible pair.
                    Make sure the units of this match the units produced by
                    the transLatLon dictionary.  For example, the EPB data
                    produces meters and the synthetic data produces feet.
                    This parameter is required if useDistFlag is True
                transStrInput: list of str - the list of transformer IDs in 
                    string form. This parameter is optional.
                saveFlag: boolean - flag to save the pretty print results to
                    a text file.  The default value is True
                savePath: pathlib obj or str - the path to save the results
                    file.  If not specified the file will save to the current
                    directory
                
                    

            Returns
            -------
                predictedTransLabels: ndarray of int (1,customers) - the 
                    predicted transformer labels for each customer.  This 
                    version uses the existing phase labels
                predictedTransStrLabels: list of str - the list of predicted 
                    transformer labels in str form
            """      
    
    labels = transLabelsOriginal[0]
    flagged = np.isin(labels, flaggedTransInput)
    # A transformer can be flagged by a different pair. Don't move a meter
    # for which none of the original neighbors were observed.
    unknown = np.zeros(len(labels), dtype=bool)
    for index in np.flatnonzero(flagged):
        neighbors = labels == labels[index]
        neighbors[index] = False
        unknown[index] = neighbors.any() and not np.isfinite(ccMatrix[index, neighbors]).any()
    _requireFits(flagged & ~unknown, mseMatrixInput, custIDInput)
    peers = nx.Graph()
    internal = {}
    for index in np.flatnonzero(flagged & ~unknown):
        peers.add_node(index)
        mse = mseMatrixInput[index]
        eligible = ~unknown & np.isfinite(mse) & (ccMatrix[index] >= ccThresh)
        eligible[index] = False
        if useDistFlag:
            eligible &= distMatrix[index] <= distThreshold
        candidates = np.flatnonzero(eligible)
        if len(candidates):
            best = min(candidates, key=lambda i: (mse[i], custIDInput[i]))
            peers.add_edge(index, best)
            if labels[index] == labels[best]:
                internal[index] = candidates[labels[candidates] == labels[index]]

    # Compatible meters that both favor their original transformer can stay
    # together even when they have different nearest neighbors.
    # Restrict that step to groups wholly on the original transformer so
    # that it cannot merge two matches pointing to different transformers.
    staying = set()
    for group in nx.connected_components(peers):
        if group.issubset(internal):
            staying.update(group)
    for index in staying:
        peers.add_edges_from((index, i) for i in internal[index] if i in staying)

    # Resolve each chain of matches as a unit. Copying a neighbor's label
    # during the search would leave stale assignments if it moved later.
    predicted = transLabelsOriginal.copy()
    groups = sorted(nx.connected_components(peers),
                    key=lambda group: (-len(group), min(custIDInput[i] for i in group)))
    claimed = set()
    newLabel = -1
    for group in groups:
        members = sorted(group)
        anchors = [i for i in members if not flagged[i]]
        if anchors:
            # An unflagged peer keeps its existing transformer.
            label = labels[anchors[0]]
        else:
            # Disconnected groups cannot all retain the same incorrect label.
            options, counts = np.unique(labels[members], return_counts=True)
            available = [(n, label) for n, label in zip(counts, options) if label not in claimed]
            if available:
                label = max(available)[1]
                claimed.add(label)
            else:
                label = newLabel
                newLabel -= 1
        predicted[0, members] = label

    predictedStr = -1
    if type(transStrInput) != int:
        names = dict(zip(labels, transStrInput))
        predictedStr = np.array([names.get(label, str(label)) for label in predicted[0]])
    return predicted, predictedStr
# End of CorrectFlaggedTransformers_WithDist

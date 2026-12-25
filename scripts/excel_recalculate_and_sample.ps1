param(
    [Parameter(Mandatory = $true)]
    [string]$Workbook,

    [Parameter(Mandatory = $true)]
    [string]$Worksheet,

    [Parameter(Mandatory = $true)]
    [string[]]$Cells,

    [switch]$Save
)

$ErrorActionPreference = "Stop"

function Release-ComObject {
    param([object]$Object)
    if ($null -ne $Object) {
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($Object)
    }
}

# Value2 returns numbers as Double and error cells as Int32 (0x800A0000 + code).
$ErrorNames = @{
    2000 = "#NULL!"; 2007 = "#DIV/0!"; 2015 = "#VALUE!"; 2023 = "#REF!"
    2029 = "#NAME?"; 2036 = "#NUM!"; 2042 = "#N/A"; 2043 = "#GETTING_DATA"
    2045 = "#SPILL!"; 2046 = "#CONNECT!"; 2047 = "#BLOCKED!"; 2048 = "#UNKNOWN!"
    2049 = "#FIELD!"; 2050 = "#CALC!"; 2051 = "#BUSY!"
}

function Convert-ValueToText {
    param([object]$Value)
    if ($Value -is [int]) {
        $code = $Value -band 0xFFFF
        if ($ErrorNames.ContainsKey($code)) { return $ErrorNames[$code] }
        return "#UNKNOWN_ERROR($code)"
    }
    if ($null -eq $Value) {
        return "<missing>"
    }
    return [string]$Value
}

$excel = $null
$workbookObject = $null
$worksheetObject = $null
$oldDisplayAlerts = $null
$oldAskToUpdateLinks = $null
$oldAutomationSecurity = $null

try {
    $fullPath = (Resolve-Path -LiteralPath $Workbook).Path

    $excel = New-Object -ComObject Excel.Application
    $oldDisplayAlerts = $excel.DisplayAlerts
    $oldAskToUpdateLinks = $excel.AskToUpdateLinks
    $oldAutomationSecurity = $excel.AutomationSecurity

    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.AskToUpdateLinks = $false
    $excel.AutomationSecurity = 3

    $workbookObject = $excel.Workbooks.Open($fullPath, 0, (-not $Save))
    $excel.CalculateFullRebuild()

    if ($Worksheet -match '^\d+$') {
        $worksheetObject = $workbookObject.Worksheets.Item([int]$Worksheet)
    }
    else {
        $worksheetObject = $workbookObject.Worksheets.Item($Worksheet)
    }

    foreach ($cellRef in $Cells) {
        $value = $worksheetObject.Range($cellRef).Value2
        Write-Output ("{0}={1}" -f $cellRef, (Convert-ValueToText $value))
    }

    if ($Save) {
        $workbookObject.Save()
    }
}
finally {
    if ($null -ne $workbookObject) {
        $workbookObject.Close($false) | Out-Null
    }

    if ($null -ne $excel) {
        if ($null -ne $oldDisplayAlerts) {
            $excel.DisplayAlerts = $oldDisplayAlerts
        }
        if ($null -ne $oldAskToUpdateLinks) {
            $excel.AskToUpdateLinks = $oldAskToUpdateLinks
        }
        if ($null -ne $oldAutomationSecurity) {
            $excel.AutomationSecurity = $oldAutomationSecurity
        }
        $excel.Quit()
    }

    Release-ComObject $worksheetObject
    Release-ComObject $workbookObject
    Release-ComObject $excel

    [System.GC]::Collect()
    [System.GC]::WaitForPendingFinalizers()
}

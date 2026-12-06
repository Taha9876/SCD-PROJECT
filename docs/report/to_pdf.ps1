# Export the report to PDF with Word (wdFormatPDF = 17).
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$docx = Join-Path $here "IdeaGate_Report.docx"
$pdf = Join-Path $here "IdeaGate_Report.pdf"
$word = New-Object -ComObject Word.Application
$word.Visible = $false
try {
  $doc = $word.Documents.Open($docx, $false, $true)
  $doc.ExportAsFixedFormat($pdf, 17)
  "pages: " + $doc.ComputeStatistics(2)
  $doc.Close($false)
} finally { $word.Quit() }

param([Parameter(Mandatory=$true)][string]$Exe,[switch]$Verify)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.IO.Compression
$assembly=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes((Resolve-Path $Exe)))
$versions=@{}
foreach($name in 'runtime','program'){
    $stream=$assembly.GetManifestResourceStream($name)
    $archive=[IO.Compression.ZipArchive]::new($stream,[IO.Compression.ZipArchiveMode]::Read)
    try{
        foreach($entry in $archive.Entries){
            if($entry.FullName -match '/(yt_dlp|yt_dlp_ejs|curl_cffi)-[^/]+\.dist-info/METADATA$'){
                $pkg=$Matches[1]
                $reader=[IO.StreamReader]::new($entry.Open())
                $meta=$reader.ReadToEnd()
                $reader.Dispose()
                $versions[$pkg]=[regex]::Match($meta,'(?m)^Version: ([^\r\n]+)').Groups[1].Value
            }
            if($entry.FullName -in @('bin/node.exe','bin/deno.exe','python.exe')){
                $tmp=[IO.Path]::GetTempFileName()
                try{
                    $out=[IO.File]::Create($tmp)
                    try{$entry.Open().CopyTo($out)}finally{$out.Dispose()}
                    $versions[$entry.Name]=[Diagnostics.FileVersionInfo]::GetVersionInfo($tmp).ProductVersion
                }finally{Remove-Item -LiteralPath $tmp}
            }
            if($entry.FullName -eq 'pack/packages.txt'){
                $reader=[IO.StreamReader]::new($entry.Open())
                $manifest=$reader.ReadToEnd().Split([char]10) | ForEach-Object {$_.Trim()}
                $reader.Dispose()
            }
        }
    }finally{$archive.Dispose();$stream.Dispose()}
}
Write-Output ("Embedded versions " + ($versions|ConvertTo-Json -Compress))
Write-Output ("Embedded manifest " + (($manifest|Where-Object {$_ -match '^(yt_dlp|curl_cffi)'}) -join ', '))
if($Verify){
    foreach($pkg in 'yt_dlp','yt_dlp_ejs'){
        $version=$versions[$pkg]
        if(!$version -or "$pkg-$version.dist-info" -notin $manifest){throw "Missing or inconsistent $pkg"}
        $req=$pkg.Replace('_','-')
        if(!(Select-String -Path requirements.txt -Pattern "^$req(\[default\])?==$([regex]::Escape($version))$")){throw "Requirement mismatch for $pkg"}
    }
    if($versions['node.exe'] -notmatch '^v?24\.' -or $versions['python.exe'] -notmatch '^3\.12\.'){throw 'Windows runtime mismatch'}
}

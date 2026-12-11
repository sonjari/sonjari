# Cargo's encoded form keeps spaces in a Windows source path inside one rustc argument.
function Get-StoreRustFlags {
    param([Parameter(Mandatory=$true)][string]$RepoRoot,
          [Parameter(Mandatory=$true)][string]$TargetDir)

    $separator = [char]31
    $flags = @()
    if ($env:CARGO_ENCODED_RUSTFLAGS) {
        $flags += $env:CARGO_ENCODED_RUSTFLAGS.Split($separator)
    } elseif ($env:RUSTFLAGS) {
        $flags += ($env:RUSTFLAGS -split '\s+' | Where-Object { $_ })
    }
    $cargo = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $env:USERPROFILE '.cargo' }
    $roots = @(
        @($env:USERPROFILE, '/build/user'),
        @($cargo, '/build/cargo'),
        @($RepoRoot, '/build/source'),
        @($TargetDir, '/build/target')
    )
    foreach ($entry in $roots) {
        $from = [IO.Path]::GetFullPath($entry[0]).TrimEnd('\', '/')
        $forward = $from.Replace('\', '/')
        foreach ($source in @($from, $forward, "\\?\$from", "//?/$forward") | Select-Object -Unique) {
            $flags += "--remap-path-prefix=$source=$($entry[1])"
        }
    }
    $flags += '-Clink-arg=/PDBALTPATH:%_PDB%'
    return ($flags -join $separator)
}

# Windows PowerShell 5.1. Synthesize locally and collect events on the speech thread.
param([Parameter(Mandatory=$true)][string]$Directory, [switch]$ReadInput)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
Add-Type -ReferencedAssemblies System.Speech -TypeDefinition @'
using System;
using System.IO;
using System.Speech.Synthesis;
using System.Collections.Generic;
public static class CueRecorder {
    public static void Record(string folder, string text) {
        var cues = new List<string>();
        using (var voice = new SpeechSynthesizer()) {
            voice.SelectVoiceByHints(VoiceGender.Male, VoiceAge.Adult, 0,
                System.Globalization.CultureInfo.GetCultureInfo("en-US"));
            if (voice.Voice.Culture.Name != "en-US")
                throw new InvalidOperationException("Install a US English desktop voice.");
            Console.WriteLine(voice.Voice.Name);
            voice.VisemeReached += (sender, e) => {
                cues.Add((e.AudioPosition.Ticks / 10000) + "," + e.Viseme);
            };
            var format = new System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,
                System.Speech.AudioFormat.AudioBitsPerSample.Sixteen,
                System.Speech.AudioFormat.AudioChannel.Mono);
            voice.SetOutputToWaveFile(Path.Combine(folder, "speech.wav"), format);
            voice.Speak(text);
        }
        if (cues.Count == 0) throw new InvalidOperationException("No viseme events");
        File.WriteAllLines(Path.Combine(folder, "cues.csv"), cues);
    }
}
'@
$phrase = "Maybe. Blue moons move slowly. Five bright stars appear above the bay."
if ($ReadInput) {
    $reader = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [Text.Encoding]::UTF8)
    $phrase = $reader.ReadToEnd()
    if ([string]::IsNullOrWhiteSpace($phrase)) { throw "Empty speech input" }
}
[CueRecorder]::Record($Directory, $phrase)

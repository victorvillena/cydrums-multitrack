# firmware/

Sonicware's update files are copyrighted and are not in this repository. Download the official CyDrums 1.1.84
update from [sonicware.co.jp](https://sonicware.co.jp) / [sonicware.com](https://sonicware.com) and place it
here, unrenamed:

```
firmware/
  cydrums/    CyDrums_v1.1.84.zip
```

Everything in this folder except this README is git-ignored. The tool checks the SHA-256 of the extracted
`.bin` (`e297d23e…2155`) and refuses any other file. Tests that need the update skip when it is missing.

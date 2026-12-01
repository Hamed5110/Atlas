<service>
  <id>AtlasWhatsApp</id>
  <name>ATLAS HCM WhatsApp gateway</name>
  <description>Evolution API (native Node) for ATLAS HCM WhatsApp. PostgreSQL on host; Redis not required (CACHE_LOCAL). No Docker Desktop.</description>
  <executable>@NODE@</executable>
  <arguments>"@EVO@\node_modules\tsx\dist\cli.mjs" ./src/main.ts</arguments>
  <workingdirectory>@EVO@</workingdirectory>
  <env name="NODE_ENV" value="production"/>
  <!-- No hard depend on postgresql-x64-N: EDB service name varies by version and breaks first start.
       delayedAutoStart + companion start-evolution.ps1 wait for Postgres TCP instead. -->
  <startmode>Automatic</startmode>
  <delayedAutoStart>true</delayedAutoStart>
  <onfailure action="restart" delay="10 sec"/>
  <onfailure action="restart" delay="30 sec"/>
  <onfailure action="restart" delay="60 sec"/>
  <resetfailure>1 hour</resetfailure>
  <stoptimeout>20 sec</stoptimeout>
  <logpath>@DATA@\logs\whatsapp</logpath>
  <log mode="roll-by-size">
    <sizeThreshold>10240</sizeThreshold>
    <keepFiles>8</keepFiles>
  </log>
</service>

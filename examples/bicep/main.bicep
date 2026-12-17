targetScope = 'resourceGroup'

@description('Azure region selected by capacity-fallback.')
param location string

@description('VM size selected by capacity-fallback.')
param vmSize string

@description('Logical availability zones selected by capacity-fallback. An empty array means regional placement.')
param availabilityZones array

output selectedPlacement object = {
  location: location
  vmSize: vmSize
  availabilityZones: availabilityZones
}

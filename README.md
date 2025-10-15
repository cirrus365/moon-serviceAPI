##The updated moon service now includes:##                                          

 1 Moon Distance Information:                                                   
    • Current distance in kilometers, miles, and Earth radii                    
    • Added to /api/v1/current endpoint                                         
    • New /api/v1/distance endpoint for detailed distance info                  
 2 Perigee and Apogee Tracking:                                                 
    • Finds next perigee (closest approach) and apogee (farthest distance)      
    • Shows distances at these points                                           
    • Added to /api/v1/next and /api/v1/distance endpoints                      
 3 Supermoon Detection:                                                         
    • Automatically detects when a full moon qualifies as a supermoon           
    • Uses standard criteria: full moon (>98% illumination) within 360,000 km   
    • Marked in current status, next events, and RSS feed                       
 4 Lunar Eclipse Predictions:                                                   
    • New /api/v1/eclipses endpoint for upcoming eclipses                       
    • Shows eclipse type (Total, Partial, Penumbral)                            
    • Indicates visibility from observer's location                             
    • Added to /api/v1/next endpoint and RSS feed                               
 5 Enhanced RSS Feed:                                                           
    • Now includes supermoon notifications                                      
    • Shows moon distance information                                           
    • Lists upcoming eclipses with visibility info                              
    • Includes perigee/apogee events                                            


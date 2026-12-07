SELECT Id, Name FROM staging_account a
WHERE a.Id NOT LIKE '001CIE0000%'
  AND a.Name NOT LIKE '%SAMPLE%'
  AND a.Name NOT LIKE '%test%'
  AND a.Name NOT LIKE '%inacti%'
  AND a.CreatedDate >= '2023-09-01T07:16:31.000+0000'
  AND a.Decede__pc = '0'
  AND Statut_du_Compte__c IS NULL